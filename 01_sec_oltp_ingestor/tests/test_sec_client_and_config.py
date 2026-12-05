"""Offline unit tests for SEC extraction and configuration resolution."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from sec_ingestor.config import load_settings
from sec_ingestor.sec_client import extract_filings_and_facts, parse_submissions


def _sample_submissions(
    name: str,
    sic: str,
    sic_desc: str,
    accn: str,
    form: str = "10-K",
    filing_date: str = "2025-02-13",
    report_date: str = "2024-12-29",
) -> dict:
    return {
        "name": name,
        "sic": sic,
        "sicDescription": sic_desc,
        "fiscalYearEnd": "1231",
        "filings": {
            "recent": {
                "accessionNumber": [accn, "0000000000-25-999999"],
                "form": [form, "8-K"],
                "filingDate": [filing_date, "2025-02-15"],
                "reportDate": [report_date, "2025-02-15"],
            }
        },
    }


def test_parse_and_extract_pharma_company_with_comparatives_and_dedup() -> None:
    accn = "0000200406-25-000010"
    submissions = _sample_submissions(
        name="JOHNSON & JOHNSON",
        sic="2834",
        sic_desc="PHARMACEUTICAL PREPARATIONS",
        accn=accn,
        form="10-K/A",
    )
    company, filing_meta = parse_submissions("0000200406", "JNJ", submissions)

    assert company.industry_group == "medical_healthcare"
    assert company.sub_industry == "pharma_biotech"
    assert list(filing_meta.keys()) == [accn]  # 8-K filtered out

    companyfacts = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            # Duplicate observation without frame vs. with frame: frame should win
                            {
                                "accn": accn,
                                "form": "10-K/A",
                                "fy": 2024,
                                "fp": "FY",
                                "start": "2024-01-01",
                                "end": "2024-12-29",
                                "val": 88820000000,
                                "filed": "2025-02-13",
                            },
                            {
                                "accn": accn,
                                "form": "10-K/A",
                                "fy": 2024,
                                "fp": "FY",
                                "start": "2024-01-01",
                                "end": "2024-12-29",
                                "val": 88821000000,
                                "filed": "2025-02-13",
                                "frame": "CY2024",
                            },
                            # Prior-year comparative row stamped fy=2024 by SEC; should resolve to 2023
                            {
                                "accn": accn,
                                "form": "10-K/A",
                                "fy": 2024,
                                "fp": "FY",
                                "start": "2023-01-02",
                                "end": "2023-12-31",
                                "val": 85159000000,
                                "filed": "2025-02-13",
                            },
                        ]
                    }
                },
                "ResearchAndDevelopmentExpense": {
                    "units": {
                        "USD": [
                            {
                                "accn": accn,
                                "form": "10-K/A",
                                "fy": 2024,
                                "fp": "FY",
                                "start": "2024-01-01",
                                "end": "2024-12-29",
                                "val": 17232000000,
                                "filed": "2025-02-13",
                            }
                        ]
                    }
                },
                "Goodwill": {
                    "units": {
                        "USD": [
                            {
                                "accn": accn,
                                "form": "10-K/A",
                                "fy": 2024,
                                "fp": "FY",
                                "end": "2024-12-29",
                                "val": 45550000000,
                                "filed": "2025-02-13",
                            }
                        ]
                    }
                },
            }
        }
    }

    filings, facts = extract_filings_and_facts(
        company=company,
        filing_meta=filing_meta,
        companyfacts=companyfacts,
        min_fiscal_year=2023,
        max_fiscal_year=None,
        replay_year=None,
        fiscal_period_filter=None,
    )

    assert len(filings) == 1
    assert filings[0].status == "amended"

    by_tag_fy = {(f.tag, f.fiscal_year): f for f in facts}
    assert by_tag_fy[("Revenues", 2024)].val == Decimal("88821000000.0000")
    assert by_tag_fy[("Revenues", 2024)].tag_scope == "core"
    assert by_tag_fy[("Revenues", 2023)].val == Decimal("85159000000.0000")

    rd = by_tag_fy[("ResearchAndDevelopmentExpense", 2024)]
    assert rd.statement_type == "income_statement"
    assert rd.period_type == "duration"
    assert rd.tag_scope == "medical_healthcare"

    gw = by_tag_fy[("Goodwill", 2024)]
    assert gw.statement_type == "balance_sheet"
    assert gw.period_type == "instant"
    assert gw.period_start is None
    assert gw.tag_scope == "medical_healthcare"


def test_extract_managed_healthcare_tags() -> None:
    accn = "0000731766-25-000010"
    submissions = _sample_submissions(
        name="UNITEDHEALTH GROUP INC",
        sic="6324",
        sic_desc="HOSPITAL & MEDICAL SERVICE PLANS",
        accn=accn,
        report_date="2024-12-31",
    )
    company, filing_meta = parse_submissions("0000731766", "UNH", submissions)
    assert company.sub_industry == "managed_healthcare"

    companyfacts = {
        "facts": {
            "us-gaap": {
                "PolicyholderBenefitsAndClaimsIncurredNet": {
                    "units": {
                        "USD": [
                            {
                                "accn": accn,
                                "form": "10-K",
                                "fy": 2024,
                                "fp": "FY",
                                "start": "2024-01-01",
                                "end": "2024-12-31",
                                "val": 264151000000,
                                "filed": "2025-02-27",
                            }
                        ]
                    }
                }
            }
        }
    }

    _, facts = extract_filings_and_facts(
        company=company,
        filing_meta=filing_meta,
        companyfacts=companyfacts,
        min_fiscal_year=2024,
        max_fiscal_year=2024,
        replay_year=2024,
        fiscal_period_filter="FY",
    )
    assert len(facts) == 1
    assert facts[0].tag == "PolicyholderBenefitsAndClaimsIncurredNet"
    assert facts[0].tag_scope == "medical_healthcare"
    assert facts[0].period_start == date(2024, 1, 1)


def test_load_settings_precedence_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    # Prevent reading local repo .env during isolated config tests
    monkeypatch.setattr("sec_ingestor.config.load_dotenv", lambda *_, **__: False)
    for var in (
        "DATABASE_URL",
        "NEON_HOST",
        "NEON_DATABASE",
        "NEON_USER",
        "NEON_PASSWORD",
        "SEC_TICKERS",
        "SEC_INDUSTRY",
        "DB_SCHEMA",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("SEC_USER_AGENT", "edgar-cdc-lakehouse tester@example.org")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/db")

    # Default industry -> medical
    default_cfg = load_settings()
    assert default_cfg.db_schema == "sec_raw"
    assert default_cfg.sec_industry == "medical"
    assert "JNJ" in default_cfg.sec_tickers and "UNH" in default_cfg.sec_tickers

    # Explicit --tickers beats --industry
    override_cfg = load_settings(tickers_override="lly, jnj, lly", industry_override="technology")
    assert override_cfg.sec_tickers == ["LLY", "JNJ"]

    # Dry-run works without DB credentials
    monkeypatch.delenv("DATABASE_URL")
    dry_cfg = load_settings(industry_override="technology", require_database=False)
    assert "AAPL" in dry_cfg.sec_tickers

    # Rejects invalid schema identifiers (SQL injection guard)
    with pytest.raises(ValueError, match="Invalid PostgreSQL schema name"):
        load_settings(schema_override="sec_raw; drop table x", require_database=False)

    # Rejects placeholder User-Agent
    monkeypatch.setenv("SEC_USER_AGENT", "edgar-cdc-lakehouse your.name@example.com")
    with pytest.raises(ValueError, match="SEC_USER_AGENT"):
        load_settings(require_database=False)
