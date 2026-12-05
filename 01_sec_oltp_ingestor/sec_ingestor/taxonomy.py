"""US-GAAP XBRL tag registry (core + industry-aware) and period validation rules."""

from __future__ import annotations

from datetime import date

from sec_ingestor.models import PeriodType, StatementType, TagSpec

ALLOWED_FORMS = frozenset({"10-K", "10-Q", "10-K/A", "10-Q/A"})
ALLOWED_PERIODS = frozenset({"FY", "Q1", "Q2", "Q3", "Q4"})


def _build_specs(
    tags: tuple[str, ...],
    statement_type: StatementType,
    period_type: PeriodType,
    tag_scope: str,
) -> dict[str, TagSpec]:
    return {
        tag: TagSpec(
            tag=tag,
            statement_type=statement_type,
            period_type=period_type,
            tag_scope=tag_scope,
        )
        for tag in tags
    }


CORE_INCOME_STATEMENT_TAGS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
    "SalesRevenueGoodsNet",
    "CostOfGoodsAndServicesSold",
    "CostOfRevenue",
    "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization",
    "GrossProfit",
    "OperatingIncomeLoss",
    "InterestExpense",
    "InterestExpenseNonoperating",
    "InterestExpenseDebt",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    "IncomeTaxExpenseBenefit",
    "NetIncomeLoss",
    "ProfitLoss",
)

CORE_BALANCE_SHEET_TAGS = (
    "Assets",
    "AssetsCurrent",
    "CashAndCashEquivalentsAtCarryingValue",
    "ShortTermInvestments",
    "MarketableSecuritiesCurrent",
    "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
    "Liabilities",
    "LiabilitiesCurrent",
    "LongTermDebtCurrent",
    "ShortTermBorrowings",
    "CommercialPaper",
    "DebtCurrent",
    "LongTermDebtNoncurrent",
    "LongTermDebt",
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    "MinorityInterest",
    "RedeemableNoncontrollingInterestEquityCarryingAmount",
    "TemporaryEquityCarryingAmountIncludingPortionAttributableToNoncontrollingInterests",
    "LiabilitiesAndStockholdersEquity",
)

# SEC 10-Q filings report cash flow items as YTD cumulative (3M/6M/9M), not standalone
# quarters, so cash flow tags use cumulative duration bands on quarterly filings.
CORE_CASH_FLOW_TAGS = (
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "DepreciationDepletionAndAmortization",
    "DepreciationAndAmortization",
)

CORE_TAG_SPECS: dict[str, TagSpec] = {
    **_build_specs(CORE_INCOME_STATEMENT_TAGS, "income_statement", "duration", "core"),
    **_build_specs(CORE_BALANCE_SHEET_TAGS, "balance_sheet", "instant", "core"),
    **_build_specs(CORE_CASH_FLOW_TAGS, "cash_flow", "duration", "core"),
}

# Industry-specific US-GAAP extensions layered on top of CORE_TAG_SPECS based on each
# company's SEC SIC classification.
INDUSTRY_TAG_SPECS: dict[str, dict[str, TagSpec]] = {
    "medical_healthcare": {
        **_build_specs(
            (
                "ResearchAndDevelopmentExpense",
                "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
                "SellingGeneralAndAdministrativeExpense",
                "SellingAndMarketingExpense",
                "GeneralAndAdministrativeExpense",
                "OperatingExpenses",
                "CostsAndExpenses",
                "PremiumsEarnedNet",
                "PolicyholderBenefitsAndClaimsIncurredNet",
                "BenefitsLossesAndExpenses",
                "HealthCareOrganizationRevenue",
            ),
            "income_statement",
            "duration",
            "medical_healthcare",
        ),
        **_build_specs(
            (
                "AccountsReceivableNetCurrent",
                "InventoryNet",
                "Goodwill",
                "IntangibleAssetsNetExcludingGoodwill",
                "FiniteLivedIntangibleAssetsNet",
                "PropertyPlantAndEquipmentNet",
                "AccountsPayableCurrent",
            ),
            "balance_sheet",
            "instant",
            "medical_healthcare",
        ),
        **_build_specs(
            (
                "PaymentsOfDividends",
                "PaymentsOfDividendsCommonStock",
                "PaymentsForRepurchaseOfCommonStock",
                "PaymentsToAcquireBusinessesNetOfCashAcquired",
                "ShareBasedCompensation",
            ),
            "cash_flow",
            "duration",
            "medical_healthcare",
        ),
    },
    "mass_consumption": {
        **_build_specs(
            (
                "SellingGeneralAndAdministrativeExpense",
                "SellingAndMarketingExpense",
                "AdvertisingExpense",
                "OperatingExpenses",
            ),
            "income_statement",
            "duration",
            "mass_consumption",
        ),
        **_build_specs(
            (
                "AccountsReceivableNetCurrent",
                "InventoryNet",
                "PropertyPlantAndEquipmentNet",
                "AccountsPayableCurrent",
                "Goodwill",
            ),
            "balance_sheet",
            "instant",
            "mass_consumption",
        ),
        **_build_specs(
            (
                "PaymentsOfDividends",
                "PaymentsOfDividendsCommonStock",
                "PaymentsForRepurchaseOfCommonStock",
            ),
            "cash_flow",
            "duration",
            "mass_consumption",
        ),
    },
    "technology": {
        **_build_specs(
            (
                "ResearchAndDevelopmentExpense",
                "SellingGeneralAndAdministrativeExpense",
                "SellingAndMarketingExpense",
                "GeneralAndAdministrativeExpense",
                "OperatingExpenses",
            ),
            "income_statement",
            "duration",
            "technology",
        ),
        **_build_specs(
            (
                "AccountsReceivableNetCurrent",
                "InventoryNet",
                "Goodwill",
                "PropertyPlantAndEquipmentNet",
                "ContractWithCustomerLiabilityCurrent",
                "DeferredRevenueCurrent",
            ),
            "balance_sheet",
            "instant",
            "technology",
        ),
        **_build_specs(
            (
                "ShareBasedCompensation",
                "PaymentsForRepurchaseOfCommonStock",
                "PaymentsOfDividendsCommonStock",
            ),
            "cash_flow",
            "duration",
            "technology",
        ),
    },
    "industrials_energy": {
        **_build_specs(
            (
                "SellingGeneralAndAdministrativeExpense",
                "ResearchAndDevelopmentExpense",
                "OperatingExpenses",
            ),
            "income_statement",
            "duration",
            "industrials_energy",
        ),
        **_build_specs(
            (
                "AccountsReceivableNetCurrent",
                "InventoryNet",
                "PropertyPlantAndEquipmentNet",
                "AccountsPayableCurrent",
                "Goodwill",
            ),
            "balance_sheet",
            "instant",
            "industrials_energy",
        ),
        **_build_specs(
            (
                "PaymentsOfDividendsCommonStock",
                "PaymentsForRepurchaseOfCommonStock",
            ),
            "cash_flow",
            "duration",
            "industrials_energy",
        ),
    },
}

# Adjusted together during --simulate-restatement so operating ratios move cleanly
# without disturbing the balance sheet equation test (Assets = Liabilities + Equity).
RESTATEMENT_TARGET_TAGS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
    "GrossProfit",
    "OperatingIncomeLoss",
    "NetIncomeLoss",
)


def tags_for_industry(industry_group: str) -> dict[str, TagSpec]:
    """Return all core XBRL TagSpecs plus any extensions registered for `industry_group`."""
    merged = dict(CORE_TAG_SPECS)
    merged.update(INDUSTRY_TAG_SPECS.get(industry_group, {}))
    return merged


def duration_matches_period(
    spec: TagSpec,
    form_type: str,
    fiscal_period: str,
    period_start: date | None,
    period_end: date,
) -> bool:
    """Filter XBRL fact durations to match SEC reporting conventions per statement type.

    Handles both calendar years and 52/53-week retail/medical calendars (including
    12-12-12-16 week quarters: ~84d Q1/Q2/Q3, ~168d Q2 YTD, ~252d Q3 YTD).
    """
    if spec.period_type == "instant":
        return period_start is None

    if period_start is None:
        return False

    days = (period_end - period_start).days

    if form_type in ("10-K", "10-K/A") or fiscal_period == "FY":
        return 345 <= days <= 385

    if spec.statement_type == "income_statement":
        return 75 <= days <= 105

    if spec.statement_type == "cash_flow":
        if fiscal_period == "Q1":
            return 75 <= days <= 105
        if fiscal_period == "Q2":
            return 155 <= days <= 200
        if fiscal_period == "Q3":
            return 240 <= days <= 295

    return False


def resolve_fact_fiscal_year(
    filing_fy: int,
    filing_report_date: date | None,
    period_end: date,
) -> int | None:
    """Resolve a fact's true fiscal year from its period_end relative to the filing report_date.

    SEC companyfacts stamps the filing's DocumentFiscalYearFocus (`fy`) onto prior-year
    comparative rows as well. Comparing `period_end` against `report_date` aligns each
    comparative row to its actual fiscal year and drops prior-FYE balance sheets embedded
    inside 10-Q filings (whose offsets are ~90/180/270 days rather than multiples of 365).
    """
    if filing_report_date is None:
        return filing_fy

    delta_days = (filing_report_date - period_end).days
    for year_offset in (0, 1, 2):
        tolerance = 7 if year_offset == 0 else 15
        if abs(delta_days - 365 * year_offset) <= tolerance:
            return filing_fy - year_offset

    return None
