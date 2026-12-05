"""CLI orchestration for SEC EDGAR ingestion and CDC restatement replay."""

from __future__ import annotations

import argparse
import logging
from collections import Counter
from contextlib import nullcontext
from decimal import Decimal

import psycopg

from sec_ingestor.config import Settings, load_settings
from sec_ingestor.db import apply_simulated_restatement, upsert_company_bundle
from sec_ingestor.industries import INDUSTRY_COHORTS
from sec_ingestor.sec_client import (
    COMPANY_FACTS_URL,
    SUBMISSIONS_URL,
    SecEdgarClient,
    extract_filings_and_facts,
    parse_submissions,
    resolve_ticker_ciks,
)
from sec_ingestor.taxonomy import ALLOWED_PERIODS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("sec_ingestor")


def run_sync(
    settings: Settings,
    max_fiscal_year: int | None,
    replay_year: int | None,
    fiscal_period_filter: str | None,
    dry_run: bool = False,
) -> None:
    """Fetch SEC EDGAR submissions and companyfacts for configured tickers and upsert to Neon."""
    with SecEdgarClient(settings.sec_user_agent, settings.rate_limit_rps) as sec:
        ticker_ciks = resolve_ticker_ciks(sec, settings.sec_tickers)
        logger.info(
            "Resolved %d tickers (schema=%s, dry_run=%s): %s",
            len(ticker_ciks),
            settings.db_schema,
            dry_run,
            list(ticker_ciks.keys()),
        )

        conn_cm = nullcontext(None) if dry_run else psycopg.connect(settings.database_url)
        with conn_cm as conn:
            for ticker, cik in ticker_ciks.items():
                submissions = sec.get_json(SUBMISSIONS_URL.format(cik=cik))
                companyfacts = sec.get_json(COMPANY_FACTS_URL.format(cik=cik))

                company, filing_meta = parse_submissions(cik, ticker, submissions)
                filings, facts = extract_filings_and_facts(
                    company=company,
                    filing_meta=filing_meta,
                    companyfacts=companyfacts,
                    min_fiscal_year=settings.min_fiscal_year,
                    max_fiscal_year=max_fiscal_year,
                    replay_year=replay_year,
                    fiscal_period_filter=fiscal_period_filter,
                )

                stmt_counts = Counter(f.statement_type for f in facts)
                scope_counts = Counter(f.tag_scope for f in facts)

                if dry_run:
                    logger.info(
                        "[DRY-RUN] %s (CIK %s | %s / %s | SIC %s): %d filings, %d facts | statements=%s | scopes=%s",
                        ticker,
                        cik,
                        company.industry_group,
                        company.sub_industry,
                        company.sic_code,
                        len(filings),
                        len(facts),
                        dict(stmt_counts),
                        dict(scope_counts),
                    )
                    continue

                assert conn is not None
                _, filing_count, fact_count = upsert_company_bundle(
                    conn,
                    settings.db_schema,
                    company,
                    filings,
                    facts,
                )
                logger.info(
                    "Synced %s (CIK %s | %s / %s | SIC %s): %d filings, %d facts | statements=%s | scopes=%s",
                    ticker,
                    cik,
                    company.industry_group,
                    company.sub_industry,
                    company.sic_code,
                    filing_count,
                    fact_count,
                    dict(stmt_counts),
                    dict(scope_counts),
                )


def run_simulate_restatement(
    settings: Settings,
    ticker: str,
    fiscal_year: int | None,
    delta_usd: Decimal,
) -> None:
    """Connect to Neon and apply a simulated 10-K/A restatement UPDATE."""
    with psycopg.connect(settings.database_url) as conn:
        apply_simulated_restatement(
            conn=conn,
            schema=settings.db_schema,
            ticker=ticker,
            fiscal_year=fiscal_year,
            delta_usd=delta_usd,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sync industry-aware SEC EDGAR XBRL filings into Neon PostgreSQL (sec_raw)."
    )
    parser.add_argument(
        "--industry",
        help=(
            "Industry cohort(s) to sync (comma-separated: "
            f"{', '.join(sorted(INDUSTRY_COHORTS))}, or all). Overrides SEC_INDUSTRY."
        ),
    )
    parser.add_argument(
        "--list-industries",
        action="store_true",
        help="Print built-in industry cohorts and ticker lists, then exit.",
    )
    parser.add_argument(
        "--tickers",
        help="Explicit comma-separated ticker list overriding --industry and SEC_TICKERS.",
    )
    parser.add_argument(
        "--schema",
        help="Target PostgreSQL schema (default: DB_SCHEMA env var or sec_raw).",
    )
    parser.add_argument(
        "--min-fiscal-year",
        type=int,
        help="Earliest fiscal year to retain (overrides SEC_MIN_FISCAL_YEAR).",
    )
    parser.add_argument(
        "--max-fiscal-year",
        type=int,
        help="Latest fiscal year to load (useful to seed history before running --replay-year).",
    )
    parser.add_argument(
        "--replay-year",
        type=int,
        help="Incrementally load filings for a single fiscal year to test INSERT CDC events.",
    )
    parser.add_argument(
        "--fiscal-period",
        choices=sorted(ALLOWED_PERIODS),
        help="Optional fiscal period filter paired with --replay-year (e.g. Q1, Q2, Q3, FY).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and parse SEC EDGAR filings and log industry/statement counts without writing to Neon.",
    )
    parser.add_argument(
        "--simulate-restatement",
        action="store_true",
        help="Apply an in-place 10-K/A UPDATE in Neon to test UPDATE CDC capture end-to-end.",
    )
    parser.add_argument(
        "--ticker",
        help="Single ticker targeted by --simulate-restatement (defaults to first configured ticker).",
    )
    parser.add_argument(
        "--fiscal-year",
        type=int,
        help="Optional fiscal year targeted by --simulate-restatement (defaults to latest FY).",
    )
    parser.add_argument(
        "--delta-usd",
        type=Decimal,
        default=Decimal("-150000000"),
        help="Signed USD adjustment applied during --simulate-restatement (default: -150000000).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.list_industries:
        for name, tickers in INDUSTRY_COHORTS.items():
            print(f"{name:18s} ({len(tickers):2d} tickers): {', '.join(tickers)}")
        return 0

    settings = load_settings(
        tickers_override=args.tickers,
        industry_override=args.industry,
        min_year_override=args.min_fiscal_year,
        schema_override=args.schema,
        require_database=not args.dry_run,
    )

    if args.simulate_restatement:
        if args.dry_run:
            raise ValueError("--dry-run cannot be combined with --simulate-restatement.")
        target_ticker = args.ticker or settings.sec_tickers[0]
        run_simulate_restatement(
            settings=settings,
            ticker=target_ticker,
            fiscal_year=args.fiscal_year,
            delta_usd=args.delta_usd,
        )
        return 0

    run_sync(
        settings=settings,
        max_fiscal_year=args.max_fiscal_year,
        replay_year=args.replay_year,
        fiscal_period_filter=args.fiscal_period,
        dry_run=args.dry_run,
    )
    return 0
