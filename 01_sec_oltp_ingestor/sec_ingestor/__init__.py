"""Modular SEC EDGAR XBRL ingestor targeting the sec_raw PostgreSQL schema."""

from sec_ingestor.config import Settings, load_settings
from sec_ingestor.industries import INDUSTRY_COHORTS, classify_sic, resolve_cohort_tickers
from sec_ingestor.models import CompanyRecord, FactRecord, FilingRecord, TagSpec

__all__ = [
    "CompanyRecord",
    "FactRecord",
    "FilingRecord",
    "INDUSTRY_COHORTS",
    "Settings",
    "TagSpec",
    "classify_sic",
    "load_settings",
    "resolve_cohort_tickers",
]
