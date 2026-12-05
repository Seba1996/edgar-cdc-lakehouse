"""Industry ticker cohorts and SEC SIC-code classification."""

from __future__ import annotations

DEFAULT_INDUSTRY = "medical"

INDUSTRY_COHORTS: dict[str, tuple[str, ...]] = {
    # Pharma, Biotech, MedTech, Life Sciences Tools, and Managed Healthcare
    "medical": (
        "JNJ",
        "PFE",
        "ABBV",
        "LLY",
        "MRK",
        "BMY",
        "MDT",
        "ABT",
        "TMO",
        "UNH",
    ),
    # Beverages, Household Staples, and Mass Retail
    "mass_consumption": (
        "KO",
        "PEP",
        "PG",
        "WMT",
        "COST",
        "MDLZ",
        "CL",
        "KMB",
    ),
    # Software, Cloud, Semiconductors, and Consumer Hardware
    "technology": (
        "AAPL",
        "MSFT",
        "NVDA",
        "ORCL",
        "ADBE",
        "CRM",
    ),
    # Heavy Industrials and Integrated Energy
    "industrials": (
        "CAT",
        "HON",
        "DE",
        "XOM",
        "CVX",
    ),
}

COHORT_ALIASES: dict[str, str] = {
    "medical": "medical",
    "medical_healthcare": "medical",
    "healthcare": "medical",
    "pharma": "medical",
    "mass_consumption": "mass_consumption",
    "consumer": "mass_consumption",
    "retail": "mass_consumption",
    "technology": "technology",
    "tech": "technology",
    "industrials": "industrials",
    "industrials_energy": "industrials",
    "energy": "industrials",
}


def resolve_cohort_tickers(industry: str) -> list[str]:
    """Resolve an industry cohort name (or comma-separated names / 'all') into unique tickers."""
    tokens = [token.strip().lower() for token in industry.split(",") if token.strip()]
    if not tokens:
        raise ValueError("Industry cohort cannot be empty.")

    selected: list[str] = []
    seen: set[str] = set()

    for token in tokens:
        if token == "all":
            cohorts = list(INDUSTRY_COHORTS.values())
        else:
            canonical = COHORT_ALIASES.get(token)
            if canonical is None:
                valid = ", ".join(sorted(INDUSTRY_COHORTS))
                raise ValueError(
                    f"Unknown industry cohort '{token}'. Valid cohorts: {valid}, all."
                )
            cohorts = [INDUSTRY_COHORTS[canonical]]

        for cohort in cohorts:
            for ticker in cohort:
                if ticker not in seen:
                    seen.add(ticker)
                    selected.append(ticker)

    return selected


def classify_sic(
    sic_code: str | None,
    sic_description: str | None = None,
) -> tuple[str, str | None]:
    """Map an SEC 4-digit SIC code into a coarse `(industry_group, sub_industry)` pair.

    Source & rationale:
    - Every issuer's `submissions/CIK{cik}.json` payload includes `sic` and
      `sicDescription` assigned from the SEC Division of Corporation Finance
      Standard Industrial Classification (SIC) Code List (derived from the U.S.
      Department of Labor 1987 SIC Manual):
      https://www.sec.gov/corpfin/division-of-corporation-finance-standard-industrial-classification-sic-code-list
    - SEC EDGAR does not expose GICS sectors, and raw SIC has 400+ granular codes.
      Grouping adjacent official SIC ranges into `industry_group` lets the ingestor
      deterministically attach industry-specific XBRL tags (e.g., R&D/intangibles
      for pharma/medtech, medical claims for managed care) with zero third-party
      metadata dependencies.
    - If a company's SIC code falls outside the explicit ranges below, a keyword
      fallback checks `sic_description` before defaulting to `("other", None)`.
    """
    if sic_code:
        digits = "".join(ch for ch in sic_code if ch.isdigit())
        if digits:
            sic = int(digits)

            # --- Medical / Healthcare & Pharma ---
            # 2833 Medicinal Chemicals, 2834 Pharmaceutical Preparations (JNJ, PFE, ABBV, LLY, MRK, BMY, ABT),
            # 2835 In Vitro/In Vivo Diagnostics, 2836 Biological Products
            if 2833 <= sic <= 2836:
                return "medical_healthcare", "pharma_biotech"
            # 3841 Surgical & Medical Instruments, 3842 Orthopedic/Surgical Appliances,
            # 3843 Dental Equipment, 3844 X-Ray Apparatus, 3845 Electromedical Apparatus (MDT),
            # 3851 Ophthalmic Goods
            if 3841 <= sic <= 3851:
                return "medical_healthcare", "medical_devices"
            # 3821 Lab Apparatus, 3826 Lab Analytical Instruments, 3827 Optical Instruments,
            # 3829 Measuring & Controlling Devices (TMO).
            # Note: 3822-3825 also include non-medical industrial controls/meters; narrow if
            # industrial instrumentation issuers are added to the universe.
            if 3821 <= sic <= 3829:
                return "medical_healthcare", "life_sciences_tools"
            # 5047 Wholesale Medical/Hospital Equipment, 5122 Wholesale Drugs & Sundries
            if sic in (5047, 5122):
                return "medical_healthcare", "healthcare_distribution"
            # 6321 Accident & Health Insurance, 6324 Hospital & Medical Service Plans (UNH)
            if sic in (6321, 6324):
                return "medical_healthcare", "managed_healthcare"
            # 8000-8099 Health Services (Clinics 8011, Hospitals 8062, Medical Labs 8071, Home Health 8082)
            if 8000 <= sic <= 8099:
                return "medical_healthcare", "healthcare_services"

            # --- Mass Consumption & Retail ---
            # 2000-2099 Food & Kindred Products (Beverages 2080/2086: KO, PEP; Snacks 2052: MDLZ)
            if 2000 <= sic <= 2099:
                return "mass_consumption", "food_and_beverages"
            # 2840-2844 Soap, Detergents & Cosmetics (PG, CL); 2621/2670 Paper Products (KMB)
            if 2840 <= sic <= 2844 or sic in (2621, 2670):
                return "mass_consumption", "household_personal_care"
            # 5300-5399 General Merchandise / Variety Stores (WMT, COST); 5400-5499 Grocery/Food Stores
            if 5300 <= sic <= 5499:
                return "mass_consumption", "mass_retail"

            # --- Technology ---
            # 3570-3579 Computer & Office Equipment (3571: AAPL); 3670-3679 Semiconductors (3674: NVDA)
            if 3570 <= sic <= 3579 or 3670 <= sic <= 3679:
                return "technology", "hardware_semiconductors"
            # 7370-7379 Computer Programming, Prepackaged Software & Data Processing (MSFT, ORCL, ADBE, CRM)
            if 7370 <= sic <= 7379:
                return "technology", "software_cloud"

            # --- Industrials & Energy ---
            # 1300-1399 Oil & Gas Extraction; 2911 Petroleum Refining (XOM, CVX)
            if 1300 <= sic <= 1399 or sic == 2911:
                return "industrials_energy", "energy"
            # 3510-3569 Industrial Machinery (Construction 3531: CAT, Farm 3523: DE);
            # 3700-3799 Transportation & Aerospace Equipment (HON)
            if 3510 <= sic <= 3569 or 3700 <= sic <= 3799:
                return "industrials_energy", "industrial_equipment"

    # Keyword fallback for unmapped SIC codes using SEC's `sicDescription` text.
    desc = (sic_description or "").lower()
    if any(kw in desc for kw in ("pharma", "biological", "surgical", "medical", "hospital", "health")):
        return "medical_healthcare", "healthcare_general"
    if any(kw in desc for kw in ("beverage", "food", "grocery", "soap", "variety store")):
        return "mass_consumption", "consumer_staples"
    if any(kw in desc for kw in ("software", "semiconductor", "computer", "data processing")):
        return "technology", "technology_general"

    return "other", None
