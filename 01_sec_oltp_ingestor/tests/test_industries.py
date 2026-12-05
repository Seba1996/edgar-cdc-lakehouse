"""Unit tests for industry cohorts and SEC SIC-code classification."""

from __future__ import annotations

import pytest

from sec_ingestor.industries import INDUSTRY_COHORTS, classify_sic, resolve_cohort_tickers


def test_resolve_medical_cohort_and_aliases() -> None:
    expected = list(INDUSTRY_COHORTS["medical"])
    assert len(expected) == 10
    assert resolve_cohort_tickers("medical") == expected
    assert resolve_cohort_tickers("healthcare") == expected
    assert resolve_cohort_tickers("pharma") == expected


def test_resolve_combined_and_all_cohorts_deduplicated() -> None:
    combined = resolve_cohort_tickers("medical,technology,medical")
    assert len(combined) == len(INDUSTRY_COHORTS["medical"]) + len(INDUSTRY_COHORTS["technology"])
    assert len(combined) == len(set(combined))

    all_tickers = resolve_cohort_tickers("all")
    expected_total = sum(len(v) for v in INDUSTRY_COHORTS.values())
    assert len(all_tickers) == expected_total
    assert "JNJ" in all_tickers and "KO" in all_tickers and "AAPL" in all_tickers


def test_resolve_unknown_cohort_raises() -> None:
    with pytest.raises(ValueError, match="Unknown industry cohort"):
        resolve_cohort_tickers("crypto")


@pytest.mark.parametrize(
    ("sic_code", "sic_description", "expected_group", "expected_sub"),
    [
        ("2834", "PHARMACEUTICAL PREPARATIONS", "medical_healthcare", "pharma_biotech"),
        ("2836", "BIOLOGICAL PRODUCTS", "medical_healthcare", "pharma_biotech"),
        ("3845", "ELECTROMEDICAL & ELECTROTHERAPEUTIC APPARATUS", "medical_healthcare", "medical_devices"),
        ("3829", "MEASURING & CONTROLLING DEVICES, NEC", "medical_healthcare", "life_sciences_tools"),
        ("5122", "WHOLESALE-DRUGS, PROPRIETARIES & DRUGGISTS' SUNDRIES", "medical_healthcare", "healthcare_distribution"),
        ("6324", "HOSPITAL & MEDICAL SERVICE PLANS", "medical_healthcare", "managed_healthcare"),
        ("8062", "SERVICES-GENERAL MEDICAL & SURGICAL HOSPITALS", "medical_healthcare", "healthcare_services"),
        ("2086", "BOTTLED & CANNED SOFT DRINKS", "mass_consumption", "food_and_beverages"),
        ("2840", "SOAP, DETERGENTS, CLEANING PREPARATIONS", "mass_consumption", "household_personal_care"),
        ("5331", "RETAIL-VARIETY STORES", "mass_consumption", "mass_retail"),
        ("3571", "ELECTRONIC COMPUTERS", "technology", "hardware_semiconductors"),
        ("7372", "SERVICES-PREPACKAGED SOFTWARE", "technology", "software_cloud"),
        ("2911", "PETROLEUM REFINING", "industrials_energy", "energy"),
        ("3531", "CONSTRUCTION MACHINERY & EQUIP", "industrials_energy", "industrial_equipment"),
        (None, "SPECIALTY HEALTHCARE SOLUTIONS", "medical_healthcare", "healthcare_general"),
        ("9999", "NONCLASSIFIABLE ESTABLISHMENTS", "other", None),
    ],
)
def test_classify_sic(
    sic_code: str | None,
    sic_description: str | None,
    expected_group: str,
    expected_sub: str | None,
) -> None:
    assert classify_sic(sic_code, sic_description) == (expected_group, expected_sub)
