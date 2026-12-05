"""Pydantic data models for SEC EDGAR raw ingestion into sec_raw."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

StatementType = Literal["income_statement", "balance_sheet", "cash_flow"]
PeriodType = Literal["instant", "duration"]


class TagSpec(BaseModel):
    """Metadata describing how an XBRL US-GAAP tag is classified and validated."""

    model_config = ConfigDict(frozen=True)

    tag: str
    statement_type: StatementType
    period_type: PeriodType
    tag_scope: str = "core"


class CompanyRecord(BaseModel):
    cik: str
    ticker: str
    entity_name: str
    sic_code: str | None = None
    sic_description: str | None = None
    industry_group: str = "other"
    sub_industry: str | None = None
    fiscal_year_end: str | None = None


class FilingRecord(BaseModel):
    accession_number: str
    cik: str
    form_type: str
    filing_date: date
    report_date: date | None = None
    fiscal_year: int
    fiscal_period: str
    status: str


class FactRecord(BaseModel):
    fact_key: str
    cik: str
    accession_number: str
    taxonomy: str
    tag: str
    statement_type: StatementType
    period_type: PeriodType
    tag_scope: str
    unit: str
    period_start: date | None = None
    period_end: date
    fiscal_year: int
    fiscal_period: str
    val: Decimal
    filed_date: date

    @model_validator(mode="after")
    def validate_period_start_matches_period_type(self) -> FactRecord:
        if self.period_type == "instant" and self.period_start is not None:
            raise ValueError(f"Instant fact {self.tag} must have period_start=None.")
        if self.period_type == "duration" and self.period_start is None:
            raise ValueError(f"Duration fact {self.tag} must have a non-null period_start.")
        return self
