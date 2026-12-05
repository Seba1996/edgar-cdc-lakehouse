"""Configuration and environment loading for the SEC EDGAR ingestor."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

from sec_ingestor.industries import DEFAULT_INDUSTRY, resolve_cohort_tickers

SCHEMA_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


class Settings(BaseModel):
    sec_user_agent: str
    sec_tickers: list[str]
    sec_industry: str | None = None
    min_fiscal_year: int = Field(ge=2009)
    rate_limit_rps: float = Field(gt=0, le=9.0)
    database_url: str
    db_schema: str = "sec_raw"

    @field_validator("sec_user_agent")
    @classmethod
    def validate_user_agent(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or "@" not in cleaned or "your.name@example.com" in cleaned:
            raise ValueError(
                "SEC_USER_AGENT must include a real app name and contact email "
                "(SEC EDGAR rejects missing or placeholder User-Agent headers with HTTP 403)."
            )
        return cleaned

    @field_validator("sec_tickers")
    @classmethod
    def validate_tickers(cls, value: list[str]) -> list[str]:
        tickers = [t.strip().upper() for t in value if t.strip()]
        if not tickers:
            raise ValueError(
                "At least one ticker must be configured via --tickers, --industry, SEC_TICKERS, or SEC_INDUSTRY."
            )
        return list(dict.fromkeys(tickers))

    @field_validator("db_schema")
    @classmethod
    def validate_db_schema(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not SCHEMA_NAME_RE.match(cleaned):
            raise ValueError(f"Invalid PostgreSQL schema name: {value!r}")
        return cleaned


def _resolve_database_url() -> str:
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if database_url:
        return database_url

    host = os.environ.get("NEON_HOST", "").strip()
    port = os.environ.get("NEON_PORT", "5432").strip()
    database = os.environ.get("NEON_DATABASE", "").strip()
    user = os.environ.get("NEON_USER", "").strip()
    password = os.environ.get("NEON_PASSWORD", "").strip()
    sslmode = os.environ.get("NEON_SSLMODE", "require").strip()

    missing = [
        name
        for name, val in (
            ("NEON_HOST", host),
            ("NEON_DATABASE", database),
            ("NEON_USER", user),
            ("NEON_PASSWORD", password),
        )
        if not val
    ]
    if missing:
        raise ValueError(
            f"Missing Neon database configuration: {', '.join(missing)} (or set DATABASE_URL)."
        )
    return (
        f"postgresql://{quote_plus(user)}:{quote_plus(password)}"
        f"@{host}:{port}/{database}?sslmode={sslmode}"
    )


def load_settings(
    tickers_override: str | None = None,
    industry_override: str | None = None,
    min_year_override: int | None = None,
    schema_override: str | None = None,
    require_database: bool = True,
) -> Settings:
    """Load configuration from environment variables (falling back to repo root .env)."""
    repo_root_env = Path(__file__).resolve().parent.parent.parent / ".env"
    if repo_root_env.exists():
        load_dotenv(repo_root_env, override=False)

    database_url = _resolve_database_url() if require_database else os.environ.get("DATABASE_URL", "")

    resolved_industry: str | None = None
    if tickers_override:
        tickers = tickers_override.split(",")
    elif industry_override:
        resolved_industry = industry_override.strip().lower()
        tickers = resolve_cohort_tickers(resolved_industry)
    elif os.environ.get("SEC_TICKERS", "").strip():
        tickers = os.environ["SEC_TICKERS"].split(",")
        resolved_industry = os.environ.get("SEC_INDUSTRY", "").strip().lower() or None
    else:
        resolved_industry = os.environ.get("SEC_INDUSTRY", DEFAULT_INDUSTRY).strip().lower()
        tickers = resolve_cohort_tickers(resolved_industry)

    min_year = (
        min_year_override
        if min_year_override is not None
        else int(os.environ.get("SEC_MIN_FISCAL_YEAR", "2021"))
    )
    db_schema = schema_override or os.environ.get("DB_SCHEMA", "sec_raw")

    return Settings(
        sec_user_agent=os.environ.get("SEC_USER_AGENT", ""),
        sec_tickers=tickers,
        sec_industry=resolved_industry,
        min_fiscal_year=min_year,
        rate_limit_rps=float(os.environ.get("SEC_RATE_LIMIT_RPS", "5")),
        database_url=database_url,
        db_schema=db_schema,
    )
