"""PostgreSQL persistence and CDC restatement replay queries for sec_raw."""

from __future__ import annotations

import logging
from decimal import Decimal

import psycopg
from psycopg import sql

from sec_ingestor.models import CompanyRecord, FactRecord, FilingRecord
from sec_ingestor.taxonomy import RESTATEMENT_TARGET_TAGS

logger = logging.getLogger("sec_ingestor.db")


def _upsert_company_query(schema: str) -> sql.Composed:
    table = sql.Identifier(schema, "companies")
    # IS DISTINCT FROM guards avoid no-op UPDATE writes on re-runs so Debezium only
    # receives WAL change events when a company, filing, or fact genuinely changes.
    return sql.SQL(
        """
        insert into {table} (
            cik
            , ticker
            , entity_name
            , sic_code
            , sic_description
            , industry_group
            , sub_industry
            , fiscal_year_end
            , updated_at
        )
        values (%s, %s, %s, %s, %s, %s, %s, %s, now())
        on conflict (cik) do update set
            ticker = excluded.ticker
            , entity_name = excluded.entity_name
            , sic_code = excluded.sic_code
            , sic_description = excluded.sic_description
            , industry_group = excluded.industry_group
            , sub_industry = excluded.sub_industry
            , fiscal_year_end = excluded.fiscal_year_end
            , updated_at = now()
        where
            {table}.ticker is distinct from excluded.ticker
            or {table}.entity_name is distinct from excluded.entity_name
            or {table}.sic_code is distinct from excluded.sic_code
            or {table}.sic_description is distinct from excluded.sic_description
            or {table}.industry_group is distinct from excluded.industry_group
            or {table}.sub_industry is distinct from excluded.sub_industry
            or {table}.fiscal_year_end is distinct from excluded.fiscal_year_end
        """
    ).format(table=table)


def _upsert_filing_query(schema: str) -> sql.Composed:
    table = sql.Identifier(schema, "filings")
    return sql.SQL(
        """
        insert into {table} (
            accession_number
            , cik
            , form_type
            , filing_date
            , report_date
            , fiscal_year
            , fiscal_period
            , status
            , updated_at
        )
        values (%s, %s, %s, %s, %s, %s, %s, %s, now())
        on conflict (accession_number) do update set
            form_type = excluded.form_type
            , filing_date = excluded.filing_date
            , report_date = excluded.report_date
            , fiscal_year = excluded.fiscal_year
            , fiscal_period = excluded.fiscal_period
            , status = excluded.status
            , updated_at = now()
        where
            {table}.form_type is distinct from excluded.form_type
            or {table}.filing_date is distinct from excluded.filing_date
            or {table}.report_date is distinct from excluded.report_date
            or {table}.fiscal_year is distinct from excluded.fiscal_year
            or {table}.fiscal_period is distinct from excluded.fiscal_period
            or {table}.status is distinct from excluded.status
        """
    ).format(table=table)


def _upsert_fact_query(schema: str) -> sql.Composed:
    table = sql.Identifier(schema, "xbrl_facts")
    return sql.SQL(
        """
        insert into {table} (
            fact_key
            , cik
            , accession_number
            , taxonomy
            , tag
            , statement_type
            , period_type
            , tag_scope
            , unit
            , period_start
            , period_end
            , fiscal_year
            , fiscal_period
            , val
            , filed_date
            , updated_at
        )
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        on conflict (fact_key) do update set
            statement_type = excluded.statement_type
            , period_type = excluded.period_type
            , tag_scope = excluded.tag_scope
            , val = excluded.val
            , filed_date = excluded.filed_date
            , fiscal_year = excluded.fiscal_year
            , fiscal_period = excluded.fiscal_period
            , updated_at = now()
        where
            {table}.statement_type is distinct from excluded.statement_type
            or {table}.period_type is distinct from excluded.period_type
            or {table}.tag_scope is distinct from excluded.tag_scope
            or {table}.val is distinct from excluded.val
            or {table}.filed_date is distinct from excluded.filed_date
            or {table}.fiscal_year is distinct from excluded.fiscal_year
            or {table}.fiscal_period is distinct from excluded.fiscal_period
        """
    ).format(table=table)


def upsert_company_bundle(
    conn: psycopg.Connection,
    schema: str,
    company: CompanyRecord,
    filings: list[FilingRecord],
    facts: list[FactRecord],
) -> tuple[int, int, int]:
    """Upsert a company, its filings, and its facts in a single transaction."""
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                _upsert_company_query(schema),
                (
                    company.cik,
                    company.ticker,
                    company.entity_name,
                    company.sic_code,
                    company.sic_description,
                    company.industry_group,
                    company.sub_industry,
                    company.fiscal_year_end,
                ),
            )
            companies_changed = cur.rowcount

            if filings:
                cur.executemany(
                    _upsert_filing_query(schema),
                    [
                        (
                            f.accession_number,
                            f.cik,
                            f.form_type,
                            f.filing_date,
                            f.report_date,
                            f.fiscal_year,
                            f.fiscal_period,
                            f.status,
                        )
                        for f in filings
                    ],
                )

            if facts:
                cur.executemany(
                    _upsert_fact_query(schema),
                    [
                        (
                            ft.fact_key,
                            ft.cik,
                            ft.accession_number,
                            ft.taxonomy,
                            ft.tag,
                            ft.statement_type,
                            ft.period_type,
                            ft.tag_scope,
                            ft.unit,
                            ft.period_start,
                            ft.period_end,
                            ft.fiscal_year,
                            ft.fiscal_period,
                            ft.val,
                            ft.filed_date,
                        )
                        for ft in facts
                    ],
                )

    return companies_changed, len(filings), len(facts)


def apply_simulated_restatement(
    conn: psycopg.Connection,
    schema: str,
    ticker: str,
    fiscal_year: int | None,
    delta_usd: Decimal,
) -> None:
    """Apply an in-place 10-K/A restatement UPDATE in Neon to test end-to-end CDC capture."""
    target_ticker = ticker.strip().upper()
    companies_tbl = sql.Identifier(schema, "companies")
    filings_tbl = sql.Identifier(schema, "filings")
    facts_tbl = sql.Identifier(schema, "xbrl_facts")

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("select cik, entity_name from {t} where ticker = %s").format(t=companies_tbl),
                (target_ticker,),
            )
            company_row = cur.fetchone()
            if company_row is None:
                raise RuntimeError(
                    f"Ticker {target_ticker} not found in {schema}.companies; run a standard sync first."
                )
            cik, entity_name = company_row

            if fiscal_year is not None:
                cur.execute(
                    sql.SQL(
                        """
                        select accession_number, fiscal_year, form_type, status
                        from {t}
                        where cik = %s
                            and fiscal_year = %s
                            and fiscal_period = 'FY'
                        order by filing_date desc
                        limit 1
                        """
                    ).format(t=filings_tbl),
                    (cik, fiscal_year),
                )
            else:
                cur.execute(
                    sql.SQL(
                        """
                        select accession_number, fiscal_year, form_type, status
                        from {t}
                        where cik = %s
                            and fiscal_period = 'FY'
                        order by fiscal_year desc, filing_date desc
                        limit 1
                        """
                    ).format(t=filings_tbl),
                    (cik,),
                )

            filing_row = cur.fetchone()
            if filing_row is None:
                raise RuntimeError(
                    f"No FY filing found in {schema}.filings for {target_ticker} (fiscal_year={fiscal_year})."
                )
            accession_number, target_fy, old_form, old_status = filing_row

            cur.execute(
                sql.SQL(
                    """
                    update {t}
                    set
                        form_type = '10-K/A'
                        , status = 'restated'
                        , filing_date = current_date
                        , updated_at = now()
                    where accession_number = %s
                    """
                ).format(t=filings_tbl),
                (accession_number,),
            )

            cur.execute(
                sql.SQL(
                    """
                    update {t}
                    set
                        val = val + %s
                        , filed_date = current_date
                        , updated_at = now()
                    where accession_number = %s
                        and fiscal_year = %s
                        and fiscal_period = 'FY'
                        and tag = any(%s)
                    returning fact_key, tag, val
                    """
                ).format(t=facts_tbl),
                (delta_usd, accession_number, target_fy, list(RESTATEMENT_TARGET_TAGS)),
            )
            updated_facts = cur.fetchall()
            if not updated_facts:
                raise RuntimeError(
                    f"No income statement facts matched for {target_ticker} "
                    f"FY{target_fy} ({accession_number})."
                )

    logger.info(
        "Applied restatement UPDATE in %s for %s (%s) FY%d accession=%s (%s/%s -> 10-K/A/restated, delta=%s USD)",
        schema,
        target_ticker,
        entity_name,
        target_fy,
        accession_number,
        old_form,
        old_status,
        delta_usd,
    )
    for fact_key, tag, new_val in updated_facts:
        logger.info("Updated fact %s [%s] -> %s", fact_key, tag, new_val)
