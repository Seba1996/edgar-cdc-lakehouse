"""Rate-limited SEC EDGAR API client and XBRL submissions/companyfacts parsers."""

from __future__ import annotations

import logging
import time
from datetime import date
from decimal import Decimal
from typing import Any

import httpx

from sec_ingestor.industries import classify_sic
from sec_ingestor.models import CompanyRecord, FactRecord, FilingRecord
from sec_ingestor.taxonomy import (
    ALLOWED_FORMS,
    ALLOWED_PERIODS,
    duration_matches_period,
    resolve_fact_fiscal_year,
    tags_for_industry,
)

logger = logging.getLogger("sec_ingestor.sec_client")

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"


class SecEdgarClient:
    """Rate-limited HTTP client for SEC EDGAR JSON APIs."""

    def __init__(self, user_agent: str, rate_limit_rps: float) -> None:
        self._min_interval = 1.0 / rate_limit_rps
        self._last_request_ts = 0.0
        self._client = httpx.Client(
            headers={
                "User-Agent": user_agent,
                "Accept": "application/json",
                "Accept-Encoding": "gzip, deflate",
            },
            timeout=30.0,
            follow_redirects=True,
        )

    def __enter__(self) -> SecEdgarClient:
        return self

    def __exit__(self, *_: object) -> None:
        self._client.close()

    def get_json(self, url: str) -> dict[str, Any]:
        for attempt in range(1, 4):
            elapsed = time.monotonic() - self._last_request_ts
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)

            self._last_request_ts = time.monotonic()
            response = self._client.get(url)

            if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                backoff = float(2**attempt)
                logger.warning(
                    "SEC API returned HTTP %s for %s; retrying in %.1fs",
                    response.status_code,
                    url,
                    backoff,
                )
                time.sleep(backoff)
                continue

            response.raise_for_status()
            return response.json()

        raise RuntimeError(f"Exhausted retries fetching {url}")


def parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    return date.fromisoformat(raw)


def resolve_ticker_ciks(client: SecEdgarClient, tickers: list[str]) -> dict[str, str]:
    payload = client.get_json(TICKERS_URL)
    lookup = {
        str(entry["ticker"]).upper(): str(entry["cik_str"]).zfill(10)
        for entry in payload.values()
    }

    resolved: dict[str, str] = {}
    missing: list[str] = []
    for ticker in tickers:
        cik = lookup.get(ticker)
        if cik is None:
            missing.append(ticker)
        else:
            resolved[ticker] = cik

    if missing:
        raise ValueError(f"Tickers not found in SEC company_tickers.json: {', '.join(missing)}")
    return resolved


def parse_submissions(
    cik: str,
    ticker: str,
    submissions: dict[str, Any],
) -> tuple[CompanyRecord, dict[str, dict[str, Any]]]:
    sic_code = str(submissions.get("sic") or "").strip() or None
    sic_description = str(submissions.get("sicDescription") or "").strip() or None
    industry_group, sub_industry = classify_sic(sic_code, sic_description)

    company = CompanyRecord(
        cik=cik,
        ticker=ticker,
        entity_name=str(submissions["name"]).strip(),
        sic_code=sic_code,
        sic_description=sic_description,
        industry_group=industry_group,
        sub_industry=sub_industry,
        fiscal_year_end=str(submissions.get("fiscalYearEnd") or "").strip() or None,
    )

    recent = submissions.get("filings", {}).get("recent", {})
    accessions = recent.get("accessionNumber", [])
    forms = recent.get("form", [])
    filing_dates = recent.get("filingDate", [])
    report_dates = recent.get("reportDate", [])

    filing_meta: dict[str, dict[str, Any]] = {}
    for accn, form, fdate, rdate in zip(accessions, forms, filing_dates, report_dates):
        if form not in ALLOWED_FORMS:
            continue
        parsed_filing_date = parse_iso_date(fdate)
        if parsed_filing_date is None:
            continue
        filing_meta[accn] = {
            "form_type": form,
            "filing_date": parsed_filing_date,
            "report_date": parse_iso_date(rdate),
        }

    return company, filing_meta


def extract_filings_and_facts(
    company: CompanyRecord,
    filing_meta: dict[str, dict[str, Any]],
    companyfacts: dict[str, Any],
    min_fiscal_year: int,
    max_fiscal_year: int | None,
    replay_year: int | None,
    fiscal_period_filter: str | None,
) -> tuple[list[FilingRecord], list[FactRecord]]:
    """Extract normalized FilingRecord and industry-aware FactRecord lists from companyfacts JSON."""
    us_gaap = companyfacts.get("facts", {}).get("us-gaap", {})
    tag_specs = tags_for_industry(company.industry_group)

    filings_by_accn: dict[str, FilingRecord] = {}
    facts_by_key: dict[str, tuple[bool, FactRecord]] = {}

    for tag in sorted(tag_specs):
        spec = tag_specs[tag]
        tag_node = us_gaap.get(tag)
        if not tag_node:
            continue

        observations = tag_node.get("units", {}).get("USD", [])
        for obs in observations:
            accn = obs.get("accn")
            form_type = obs.get("form")
            filing_fy = obs.get("fy")
            filing_fp = obs.get("fp")
            raw_val = obs.get("val")
            raw_end = obs.get("end")
            raw_filed = obs.get("filed")

            if (
                not accn
                or form_type not in ALLOWED_FORMS
                or filing_fy is None
                or filing_fp not in ALLOWED_PERIODS
                or raw_val is None
                or not raw_end
                or not raw_filed
            ):
                continue

            meta = filing_meta.get(accn)
            if meta is None:
                continue

            filing_fy_int = int(filing_fy)
            if replay_year is not None and filing_fy_int != replay_year:
                continue
            if fiscal_period_filter is not None and filing_fp != fiscal_period_filter:
                continue
            if max_fiscal_year is not None and filing_fy_int > max_fiscal_year:
                continue

            period_start = parse_iso_date(obs.get("start"))
            period_end = parse_iso_date(raw_end)
            filed_date = parse_iso_date(raw_filed)
            if period_end is None or filed_date is None:
                continue

            if not duration_matches_period(spec, form_type, filing_fp, period_start, period_end):
                continue

            fact_fy = resolve_fact_fiscal_year(filing_fy_int, meta["report_date"], period_end)
            if fact_fy is None:
                continue
            if fact_fy < min_fiscal_year:
                continue
            if max_fiscal_year is not None and fact_fy > max_fiscal_year:
                continue

            if accn not in filings_by_accn:
                filings_by_accn[accn] = FilingRecord(
                    accession_number=accn,
                    cik=company.cik,
                    form_type=meta["form_type"],
                    filing_date=meta["filing_date"],
                    report_date=meta["report_date"],
                    fiscal_year=filing_fy_int,
                    fiscal_period=filing_fp,
                    status="amended" if meta["form_type"].endswith("/A") else "filed",
                )

            start_token = period_start.isoformat() if period_start else "INSTANT"
            fact_key = f"{company.cik}|{accn}|us-gaap|{tag}|USD|{start_token}|{period_end.isoformat()}"
            has_frame = bool(obs.get("frame"))

            record = FactRecord(
                fact_key=fact_key,
                cik=company.cik,
                accession_number=accn,
                taxonomy="us-gaap",
                tag=tag,
                statement_type=spec.statement_type,
                period_type=spec.period_type,
                tag_scope=spec.tag_scope,
                unit="USD",
                period_start=period_start,
                period_end=period_end,
                fiscal_year=fact_fy,
                fiscal_period=filing_fp,
                val=Decimal(str(raw_val)).quantize(Decimal("0.0001")),
                filed_date=filed_date,
            )

            existing = facts_by_key.get(fact_key)
            if existing is None or (has_frame and not existing[0]):
                facts_by_key[fact_key] = (has_frame, record)

    return list(filings_by_accn.values()), [entry[1] for entry in facts_by_key.values()]
