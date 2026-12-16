from app.tools.base import Tool
from app.tools.builtin.accounting import (
    ArCollectionsTool,
    BudgetVarianceTool,
    CashFlow13WeekTool,
    FinancialStatementsTool,
    PriceVolumeMixTool,
    TransactionAnalyzerTool,
)
from app.tools.builtin.automation import (
    CronScheduleTool,
    DataProfilerTool,
    DocumentExtractorTool,
    RulesEngineTool,
)
from app.tools.builtin.business import (
    BreakEvenTool,
    CurrencyConvertTool,
    LoanAmortizationTool,
    MeetingPlannerTool,
    PublicHolidaysTool,
)
from app.tools.builtin.compliance import CarbonFootprintTool, ContractRiskScannerTool
from app.tools.builtin.cyber import (
    CyberRiskQuantifierTool,
    LookalikeDomainsTool,
    PhishingAnalyzerTool,
    SecurityPostureTool,
)
from app.tools.builtin.efficiency import (
    SaasSpendAuditTool,
    StaffingPlannerTool,
    WorkingCapitalTool,
)
from app.tools.builtin.finance import CashRunwayTool, CustomerEconomicsTool, RevenueForecastTool
from app.tools.builtin.forecasting import (
    AbTestAnalyzerTool,
    AnomalyDetectionTool,
    InventoryOptimizerTool,
    MonteCarloTool,
    RfmSegmentationTool,
    TimeSeriesForecastTool,
)
from app.tools.builtin.governance import (
    BusinessHealthTool,
    PrivacyDataMapTool,
    ProcessMiningTool,
    RiskRegisterTool,
)
from app.tools.builtin.growth import (
    FundingRoundTool,
    HiringImpactTool,
    NpvIrrTool,
    PipelineForecastTool,
    PricingOptimizerTool,
    SaasMetricsTool,
)
from app.tools.builtin.market_research import (
    CompetitorLandscapeTool,
    InterviewSynthesizerTool,
    PriceSensitivityTool,
)
from app.tools.builtin.operations import BusinessDaysTool, InvoiceBuilderTool
from app.tools.builtin.people import (
    AttritionAnalyzerTool,
    PayEquityTool,
    RecruitingFunnelTool,
    ShiftSchedulerTool,
)
from app.tools.builtin.product_ops import (
    DealDeskQuoteTool,
    FeaturePrioritizerTool,
    TicketTriageTool,
)
from app.tools.builtin.research import (
    AppStoreResearchTool,
    AttentionTrendsTool,
    CompanyFinancialsTool,
    CountryIndicatorsTool,
    LegalEntityLookupTool,
    OpenSourceTractionTool,
    ScholarlySearchTool,
)
from app.tools.builtin.revenue import (
    ChurnRiskTool,
    CohortRetentionTool,
    CommissionCalculatorTool,
    LeadScoringTool,
    MarketingBudgetTool,
    NpsAnalyzerTool,
)
from app.tools.builtin.security import (
    EmailSecurityTool,
    JwtInspectTool,
    PasswordBreachRangeTool,
    PortExposureTool,
    WebsiteSecurityTool,
)
from app.tools.builtin.strategy import (
    DecisionMatrixTool,
    MarketSizingTool,
    OkrScorerTool,
    ProjectEstimatorTool,
)
from app.tools.builtin.supply_chain import (
    AbcXyzTool,
    RouteOptimizerTool,
    SupplierScorecardTool,
)
from app.tools.builtin.tasks import TaskCompleteTool, TaskCreateTool, TaskListTool
from app.tools.builtin.utility import CalculatorTool, CurrentTimeTool
from app.tools.builtin.web import WeatherTool, WikipediaTool
from app.tools.search import WebSearchTool

BUILTIN_TOOLS: list[type[Tool]] = [  # type: ignore[type-arg]
    # finance
    CashRunwayTool,
    CustomerEconomicsTool,
    RevenueForecastTool,
    BreakEvenTool,
    LoanAmortizationTool,
    NpvIrrTool,
    HiringImpactTool,
    # growth & fundraising
    SaasMetricsTool,
    PricingOptimizerTool,
    PipelineForecastTool,
    FundingRoundTool,
    # forecasting, statistics & machine learning
    TimeSeriesForecastTool,
    AnomalyDetectionTool,
    AbTestAnalyzerTool,
    MonteCarloTool,
    InventoryOptimizerTool,
    RfmSegmentationTool,
    # sales & customers
    LeadScoringTool,
    ChurnRiskTool,
    CohortRetentionTool,
    CommissionCalculatorTool,
    NpsAnalyzerTool,
    MarketingBudgetTool,
    # strategy & planning
    DecisionMatrixTool,
    MarketSizingTool,
    ProjectEstimatorTool,
    OkrScorerTool,
    # operations efficiency, compliance & ESG
    StaffingPlannerTool,
    WorkingCapitalTool,
    SaasSpendAuditTool,
    ContractRiskScannerTool,
    CarbonFootprintTool,
    # finance operations & accounting
    FinancialStatementsTool,
    CashFlow13WeekTool,
    ArCollectionsTool,
    BudgetVarianceTool,
    TransactionAnalyzerTool,
    PriceVolumeMixTool,
    # people operations
    PayEquityTool,
    AttritionAnalyzerTool,
    RecruitingFunnelTool,
    ShiftSchedulerTool,
    # supply chain & logistics
    SupplierScorecardTool,
    AbcXyzTool,
    RouteOptimizerTool,
    # product, support & deal desk
    FeaturePrioritizerTool,
    TicketTriageTool,
    DealDeskQuoteTool,
    # governance, risk & executive
    PrivacyDataMapTool,
    RiskRegisterTool,
    ProcessMiningTool,
    BusinessHealthTool,
    # research & market intelligence
    ScholarlySearchTool,
    CompanyFinancialsTool,
    LegalEntityLookupTool,
    OpenSourceTractionTool,
    AttentionTrendsTool,
    CountryIndicatorsTool,
    AppStoreResearchTool,
    PriceSensitivityTool,
    InterviewSynthesizerTool,
    CompetitorLandscapeTool,
    # automation
    CronScheduleTool,
    DataProfilerTool,
    DocumentExtractorTool,
    RulesEngineTool,
    # business operations
    CurrencyConvertTool,
    MeetingPlannerTool,
    PublicHolidaysTool,
    BusinessDaysTool,
    InvoiceBuilderTool,
    # productivity (persistent)
    TaskCreateTool,
    TaskListTool,
    TaskCompleteTool,
    # information
    WebSearchTool,
    WeatherTool,
    WikipediaTool,
    CalculatorTool,
    CurrentTimeTool,
    # security lab (defensive only)
    EmailSecurityTool,
    WebsiteSecurityTool,
    PortExposureTool,
    JwtInspectTool,
    PasswordBreachRangeTool,
    PhishingAnalyzerTool,
    LookalikeDomainsTool,
    SecurityPostureTool,
    CyberRiskQuantifierTool,
]
