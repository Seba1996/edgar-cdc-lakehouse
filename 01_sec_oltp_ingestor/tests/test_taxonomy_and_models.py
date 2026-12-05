"""Unit tests for XBRL taxonomy specs, accounting invariants, and period/FY alignment."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from sec_ingestor.models import FactRecord, TagSpec
from sec_ingestor.taxonomy import (
    CORE_TAG_SPECS,
    duration_matches_period,
    resolve_fact_fiscal_year,
    tags_for_industry,
)


def test_tags_for_medical_layers_extensions_on_core() -> None:
    medical_tags = tags_for_industry("medical_healthcare")
    assert set(CORE_TAG_SPECS).issubset(medical_tags)
    assert medical_tags["Revenues"].tag_scope == "core"
    assert medical_tags["Revenues"].statement_type == "income_statement"
    assert medical_tags["Revenues"].period_type == "duration"

    assert medical_tags["Assets"].period_type == "instant"
    assert medical_tags["Assets"].statement_type == "balance_sheet"

    # Medical-specific Pharma / MedTech / Managed Care extensions
    for tag in (
        "ResearchAndDevelopmentExpense",
        "SellingGeneralAndAdministrativeExpense",
        "Goodwill",
        "IntangibleAssetsNetExcludingGoodwill",
        "PremiumsEarnedNet",
        "PolicyholderBenefitsAndClaimsIncurredNet",
    ):
        assert tag in medical_tags
        assert medical_tags[tag].tag_scope == "medical_healthcare"

    # Unknown industry falls back to core tags only
    assert tags_for_industry("other") == CORE_TAG_SPECS


def test_fact_record_enforces_instant_vs_duration_period_start() -> None:
    base = dict(
        fact_key="0000200406|0000200406-25-000001|us-gaap|Assets|USD|INSTANT|2024-12-29",
        cik="0000200406",
        accession_number="0000200406-25-000001",
        taxonomy="us-gaap",
        tag="Assets",
        statement_type="balance_sheet",
        period_type="instant",
        tag_scope="core",
        unit="USD",
        period_end=date(2024, 12, 29),
        fiscal_year=2024,
        fiscal_period="FY",
        val=Decimal("180104000000.0000"),
        filed_date=date(2025, 2, 13),
    )

    valid_instant = FactRecord(period_start=None, **base)
    assert valid_instant.period_start is None

    with pytest.raises(ValidationError, match="Instant fact"):
        FactRecord(period_start=date(2024, 1, 1), **base)

    duration_kwargs = {
        **base,
        "tag": "Revenues",
        "statement_type": "income_statement",
        "period_type": "duration",
    }
    valid_duration = FactRecord(period_start=date(2024, 1, 1), **duration_kwargs)
    assert valid_duration.period_start == date(2024, 1, 1)

    with pytest.raises(ValidationError, match="Duration fact"):
        FactRecord(period_start=None, **duration_kwargs)


def test_duration_matches_period_rules() -> None:
    bs_spec = TagSpec(tag="Assets", statement_type="balance_sheet", period_type="instant")
    is_spec = TagSpec(tag="Revenues", statement_type="income_statement", period_type="duration")
    cf_spec = TagSpec(
        tag="NetCashProvidedByUsedInOperatingActivities",
        statement_type="cash_flow",
        period_type="duration",
    )

    # Balance Sheet instant
    assert duration_matches_period(bs_spec, "10-Q", "Q1", None, date(2025, 3, 30))
    assert not duration_matches_period(bs_spec, "10-Q", "Q1", date(2025, 1, 1), date(2025, 3, 30))

    # 10-K full year (calendar + 52/53-week)
    assert duration_matches_period(is_spec, "10-K", "FY", date(2024, 1, 1), date(2024, 12, 29))
    assert not duration_matches_period(is_spec, "10-K", "FY", date(2024, 10, 1), date(2024, 12, 29))

    # 10-Q Income Statement: standalone quarter only (reject YTD 6M)
    assert duration_matches_period(is_spec, "10-Q", "Q2", date(2025, 4, 1), date(2025, 6, 29))
    assert not duration_matches_period(is_spec, "10-Q", "Q2", date(2025, 1, 1), date(2025, 6, 29))

    # 10-Q Cash Flow: cumulative YTD bands (3M / 6M / 9M)
    assert duration_matches_period(cf_spec, "10-Q", "Q1", date(2025, 1, 1), date(2025, 3, 30))
    assert duration_matches_period(cf_spec, "10-Q", "Q2", date(2025, 1, 1), date(2025, 6, 29))
    assert not duration_matches_period(cf_spec, "10-Q", "Q2", date(2025, 4, 1), date(2025, 6, 29))
    assert duration_matches_period(cf_spec, "10-Q", "Q3", date(2025, 1, 1), date(2025, 9, 28))


def test_resolve_fact_fiscal_year_aligns_comparatives_and_drops_prior_fye_in_10q() -> None:
    report_date = date(2025, 3, 30)
    assert resolve_fact_fiscal_year(2025, report_date, date(2025, 3, 30)) == 2025
    assert resolve_fact_fiscal_year(2025, report_date, date(2024, 3, 31)) == 2024
    assert resolve_fact_fiscal_year(2025, report_date, date(2023, 4, 2)) == 2023
    # Prior-FYE balance sheet (~90 days before Q1 report_date) should be dropped
    assert resolve_fact_fiscal_year(2025, report_date, date(2024, 12, 29)) is None
