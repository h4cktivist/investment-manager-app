from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.enums import AssetClass, PaymentKind, PayoutFrequency, PortfolioKind, TxType

#: псевдоним для аннотаций внутри моделей, где поле называется ``date``
RatingDate = date


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ портфели


class PortfolioBase(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    kind: PortfolioKind = PortfolioKind.BROKER
    base_currency: str = "RUB"
    broker: str | None = None
    opened_at: date | None = None
    note: str | None = None


class PortfolioCreate(PortfolioBase):
    pass


class PortfolioUpdate(BaseModel):
    name: str | None = None
    kind: PortfolioKind | None = None
    base_currency: str | None = None
    broker: str | None = None
    opened_at: date | None = None
    note: str | None = None
    is_archived: bool | None = None


class PortfolioOut(ORMModel, PortfolioBase):
    id: int
    is_archived: bool


class PortfolioWithValue(PortfolioOut):
    total_value: float
    total_pnl: float
    total_pnl_pct: float | None
    day_change: float
    positions_count: int


# -------------------------------------------------------------------- активы


class AssetOut(ORMModel):
    id: int
    secid: str
    name: str
    short_name: str | None
    asset_class: str
    currency: str
    engine: str | None
    market: str | None
    board: str | None
    isin: str | None
    lot_size: int
    sector: str | None
    face_value: float | None
    initial_face_value: float | None
    coupon_rate: float | None
    coupon_period: int | None
    maturity_date: date | None
    offer_date: date | None
    is_custom: bool
    annual_rate: float | None
    payout_frequency: str | None
    manual_price: float | None
    capitalization: bool
    start_date: date | None
    end_date: date | None
    is_active: bool
    issuer_id: int | None = None


class CustomAssetCreate(BaseModel):
    """Кастомный актив: вклад, накопительный счёт, что угодно вне биржи."""

    secid: str = Field(min_length=1, max_length=64, description="Уникальный код, например DEPOSIT-SBER")
    name: str = Field(min_length=1, max_length=256)
    asset_class: Literal[AssetClass.DEPOSIT, AssetClass.CUSTOM] = AssetClass.DEPOSIT
    currency: str = "RUB"
    manual_price: float = Field(default=1.0, gt=0, description="Цена единицы; для вклада оставьте 1")
    annual_rate: float | None = Field(default=None, description="Ставка, % годовых")
    payout_frequency: PayoutFrequency = PayoutFrequency.MONTHLY
    capitalization: bool = False
    start_date: date | None = None
    end_date: date | None = None
    note: str | None = None

    @field_validator("secid")
    @classmethod
    def upper(cls, v: str) -> str:
        return v.strip().upper()


class AssetUpdate(BaseModel):
    name: str | None = None
    short_name: str | None = None
    sector: str | None = None
    manual_price: float | None = None
    annual_rate: float | None = None
    payout_frequency: PayoutFrequency | None = None
    capitalization: bool | None = None
    start_date: date | None = None
    end_date: date | None = None
    face_value: float | None = None
    coupon_rate: float | None = None
    maturity_date: date | None = None
    is_active: bool | None = None
    issuer_id: int | None = None


class AssetSearchResult(BaseModel):
    secid: str
    name: str | None
    short_name: str | None
    isin: str | None
    asset_class: str
    board: str | None
    in_portfolio: bool = False
    issuer: str | None = None
    issuer_inn: str | None = None


class AssetQuoteOut(BaseModel):
    secid: str
    name: str | None = None
    asset_class: str
    is_bond: bool = False
    price: float | None = Field(default=None, description="Чистая цена за единицу, рубли")
    accrued_interest: float | None = Field(default=None, description="НКД за единицу, рубли")
    as_of: date | None = None
    source: str | None = None


class ResearchPoint(BaseModel):
    date: date
    close: float = Field(description="Цена закрытия за единицу, валюта инструмента")
    close_pct: float | None = Field(
        default=None, description="Для облигаций — цена в процентах от номинала"
    )
    accrued_interest: float | None = None
    volume: float | None = Field(default=None, description="Оборот за день, валюта инструмента")


class ResearchWindowReturns(BaseModel):
    week: float | None = None
    month: float | None = None
    quarter: float | None = None
    half_year: float | None = None
    ytd: float | None = None
    year: float | None = None
    three_years: float | None = None


class ResearchStats(BaseModel):
    observations: int = 0
    start: date | None = None
    end: date | None = None
    first: float | None = None
    last: float | None = None
    high: float | None = None
    low: float | None = None
    high_52w: float | None = None
    low_52w: float | None = None
    volatility: float | None = Field(default=None, description="Годовая волатильность, доля")
    max_drawdown: float | None = Field(default=None, description="Максимальная просадка, доля")
    total_return: float | None = None
    annual_return: float | None = None
    avg_turnover: float | None = None
    returns: ResearchWindowReturns = Field(default_factory=ResearchWindowReturns)


class ResearchPayment(BaseModel):
    date: date
    kind: str
    value: float
    is_forecast: bool = False


class ResearchCoupon(BaseModel):
    date: date
    value: float
    is_forecast: bool = False


class ResearchBond(BaseModel):
    clean_price: float | None = None
    clean_price_pct: float | None = None
    accrued_interest: float | None = None
    dirty_price: float | None = None
    face_value: float | None = None
    current_yield: float | None = None
    simple_yield: float | None = None
    effective_yield: float | None = None
    macaulay_duration_years: float | None = None
    duration_days: int | None = None
    modified_duration: float | None = None
    # Изменение цены одной бумаги при сдвиге доходности на 1 б.п., ₽
    dv01: float | None = None
    convexity: float | None = None
    z_spread: float | None = None
    z_spread_date: date | None = None
    yield_to_offer: float | None = None
    oas: float | None = None
    yield_to_amortization: float | None = None
    amortization_date: date | None = None
    days_to_maturity: int | None = None
    maturity_date: date | None = None
    offer_date: date | None = None
    coupon_rate: float | None = None
    annual_coupon: float | None = None
    coupons_per_year: int | None = None
    coupon_period_days: int | None = None
    next_payment_date: date | None = None
    next_payment_value: float | None = None
    total_future_cash: float | None = None
    is_estimate: bool = False
    payments: list[ResearchPayment] = Field(default_factory=list)
    coupon_calendar: list[ResearchCoupon] = Field(default_factory=list)


class ResearchDividend(BaseModel):
    record_date: date
    value: float
    currency: str | None = None


class ResearchDividends(BaseModel):
    ttm: float | None = None
    yield_ttm: float | None = None
    last_value: float | None = None
    last_record_date: date | None = None
    items: list[ResearchDividend] = Field(default_factory=list)


class CreditRatingEntry(BaseModel):
    agency: str
    rating: str
    outlook: str | None = Field(default=None, description="Прогноз агентства")
    #: имя поля ``date`` перекрывает тип ``date`` в теле класса, поэтому
    #: для аннотации используем псевдоним (from __future__ import annotations)
    date: RatingDate | None = Field(default=None, description="Дата решения")
    action: str | None = Field(default=None, description="Событие в истории")
    previous: str | None = Field(default=None, description="Предыдущий рейтинг")


class IssuerCreditRatings(BaseModel):
    issuer: str | None = None
    inn: str | None = None
    source: str | None = None
    url: str | None = None
    current: list[CreditRatingEntry] = Field(default_factory=list)
    history: list[CreditRatingEntry] = Field(default_factory=list)


class AssetResearchOut(BaseModel):
    secid: str
    name: str
    short_name: str | None = None
    isin: str | None = None
    asset_class: str
    currency: str = "RUB"
    engine: str | None = None
    market: str | None = None
    board: str | None = None
    lot_size: int = 1
    is_traded: bool = True
    is_custom: bool = False
    in_portfolio: bool = False
    asset_id: int | None = None
    issuer_id: int | None = None
    issuer: str | None = None
    issuer_inn: str | None = None
    face_value: float | None = None
    coupon_rate: float | None = None
    maturity_date: date | None = None
    offer_date: date | None = None
    last_price: float | None = None
    prev_close: float | None = None
    change_pct: float | None = None
    price_date: date | None = None
    price_source: str | None = None
    # Годовая инфляция, % — для реальных доходностей по Фишеру
    inflation: float | None = None
    stats: ResearchStats = Field(default_factory=ResearchStats)
    bond: ResearchBond | None = None
    dividends: ResearchDividends | None = None
    ratings: IssuerCreditRatings | None = None
    points: list[ResearchPoint] = Field(default_factory=list)


# ------------------------------------------------------------------- сделки


class TransactionBase(BaseModel):
    portfolio_id: int
    type: TxType
    executed_at: datetime
    secid: str | None = Field(default=None, description="Тикер; не нужен для DEPOSIT/WITHDRAWAL")
    price: float = 0
    quantity: float = 0
    amount: float | None = Field(default=None, description="Если не задано — price × quantity")
    fee: float = 0
    tax: float = 0
    accrued_interest: float = Field(default=0, description="НКД")
    currency: str = "RUB"
    note: str | None = None
    do_not_adjust_cash: bool = False

    @field_validator("secid")
    @classmethod
    def upper(cls, v: str | None) -> str | None:
        return v.strip().upper() if v else None


class TransactionCreate(TransactionBase):
    pass


class TransactionUpdate(BaseModel):
    type: TxType | None = None
    executed_at: datetime | None = None
    price: float | None = None
    quantity: float | None = None
    amount: float | None = None
    fee: float | None = None
    tax: float | None = None
    accrued_interest: float | None = None
    note: str | None = None
    do_not_adjust_cash: bool | None = None


class TransactionOut(ORMModel):
    id: int
    portfolio_id: int
    portfolio_name: str | None = None
    asset_id: int | None
    secid: str | None = None
    asset_name: str | None = None
    asset_class: str | None = None
    type: str
    executed_at: datetime
    price: float
    quantity: float
    amount: float
    fee: float
    tax: float
    accrued_interest: float
    currency: str
    note: str | None
    source: str
    do_not_adjust_cash: bool


class TransactionPage(BaseModel):
    items: list[TransactionOut]
    total: int
    limit: int
    offset: int


# ------------------------------------------------------------------- импорт


class ImportPreviewRow(BaseModel):
    line: int
    event: str
    type: str
    executed_at: str
    symbol: str | None
    price: float
    quantity: float
    amount: float
    fee: float
    accrued_interest: float
    currency: str
    note: str | None
    warnings: list[str]
    amount_rule: str | None
    external_id: str
    is_duplicate: bool = False


class ImportPreview(BaseModel):
    filename: str
    total_lines: int
    parsed: int
    errors: list[dict[str, Any]]
    duplicates: int
    new_symbols: list[str]
    known_symbols: list[str]
    rows: list[ImportPreviewRow]
    summary: dict[str, int]


class ImportCommitResult(BaseModel):
    batch_id: int
    imported: int
    skipped: int
    failed: int
    created_assets: list[str]
    unresolved_assets: list[str]
    errors: list[dict[str, Any]]


class ImportBatchOut(ORMModel):
    id: int
    portfolio_id: int | None
    filename: str
    format: str
    status: str
    total_rows: int
    imported: int
    skipped: int
    failed: int
    created_at: datetime


# ---------------------------------------------------------------- календарь


class CalendarItem(BaseModel):
    asset_id: int
    secid: str
    name: str
    asset_class: str
    kind: str
    payment_date: date
    record_date: date | None
    value_per_unit: float
    quantity: float
    amount: float
    currency: str
    is_forecast: bool
    is_paid: bool = False
    note: str | None = None


class CalendarMonth(BaseModel):
    month: str
    amount: float
    count: int


class CalendarResponse(BaseModel):
    date_from: date
    date_to: date
    items: list[CalendarItem]
    by_month: list[CalendarMonth]
    total_amount: float
    next_payment: CalendarItem | None = None


class BookPaymentRequest(BaseModel):
    """Ручное зачисление выплаты из календаря в сделки."""

    asset_id: int
    kind: PaymentKind
    payment_date: date
    portfolio_ids: list[int] | None = Field(
        default=None,
        description="Портфели для зачисления. Пусто — все, где была открыта позиция",
    )


class BookedPaymentOut(BaseModel):
    created: bool
    transaction_id: int | None
    portfolio_id: int
    portfolio_name: str
    quantity: float
    amount: float
    tax: float = 0.0


class BookPaymentResponse(BaseModel):
    asset_id: int
    secid: str
    kind: str
    payment_date: date
    items: list[BookedPaymentOut]


# ------------------------------------------------------------------ прочее


class SyncRequest(BaseModel):
    secids: list[str] | None = None
    with_history: bool = True
    with_schedule: bool = True
    with_benchmarks: bool = True


class SyncResult(BaseModel):
    assets_updated: int
    prices_loaded: int
    payments_loaded: int
    benchmarks_updated: int
    quotes_updated: int
    errors: list[str]


class HealthOut(BaseModel):
    status: str
    database: bool
    quote_provider: str
    quote_delayed: bool
    ws_clients: int
    assets: int
    transactions: int


# -------------------------------------------------------------------- опционы


class OptionLegIn(BaseModel):
    """Нога опционной позиции: акция, call или put."""

    kind: Literal["stock", "call", "put"]
    side: Literal["long", "short"]
    quantity: float = Field(gt=0)
    entry_price: float = Field(ge=0)
    strike: float | None = Field(default=None, gt=0)
    expiry: date | None = None
    iv: float | None = Field(default=None, ge=0, le=5)
    lotsize: int | None = Field(default=None, ge=1)
    secid: str | None = None
    name: str | None = None


class OptionRollIn(BaseModel):
    """Ролл одной ноги: закрыть старую и открыть такую же с новыми параметрами."""

    leg_index: int = Field(ge=0)
    new_expiry: date
    new_strike: float = Field(gt=0)
    new_price: float = Field(ge=0)
    new_iv: float | None = Field(default=None, ge=0, le=5)
    new_lotsize: int | None = Field(default=None, ge=1)
    new_secid: str | None = None
    close_price: float | None = Field(default=None, ge=0)


class OptionStrategyIn(BaseModel):
    underlying: str = Field(min_length=1)
    spot: float = Field(gt=0)
    legs: list[OptionLegIn] = Field(min_length=1)
    roll: OptionRollIn | None = None
    cash: float | None = Field(default=None, ge=0)


# --------------------------------------------------------------------- МСФО


class IfrsIssuerBase(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    inn: str | None = Field(default=None, max_length=16)
    note: str | None = None


class IfrsIssuerCreate(IfrsIssuerBase):
    #: тикеры акций и облигаций эмитента; отсутствующие в базе заводятся по ISS
    secids: list[str] = Field(default_factory=list)


class IfrsIssuerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    inn: str | None = Field(default=None, max_length=16)
    note: str | None = None


class IfrsAssetLink(BaseModel):
    secid: str = Field(min_length=1, max_length=64)

    @field_validator("secid")
    @classmethod
    def upper(cls, v: str) -> str:
        return v.strip().upper()


class IfrsAssetRef(BaseModel):
    id: int
    secid: str
    name: str
    short_name: str | None = None
    asset_class: str


class IfrsIssuerOut(IfrsIssuerBase):
    id: int
    reports_count: int = 0
    assets: list[IfrsAssetRef] = Field(default_factory=list)


class IfrsFigureOut(BaseModel):
    id: int | None = None
    metric: str
    section: str
    title: str
    value: float
    raw_value: str | None = None
    raw_label: str | None = None
    is_derived: bool = False


class IfrsReportOut(BaseModel):
    id: int
    issuer_id: int
    issuer_name: str
    fiscal_year: int
    period_type: str
    period_start: date | None = None
    period_end: date | None = None
    currency: str
    scale: float
    filename: str
    file_format: str
    size_bytes: int
    status: str
    warnings: list[str] = Field(default_factory=list)
    figures_count: int
    note: str | None = None
    created_at: datetime


class IfrsReportDetail(IfrsReportOut):
    figures: list[IfrsFigureOut] = Field(default_factory=list)


class IfrsFigureUpdate(BaseModel):
    value: float


class IfrsMetricOut(BaseModel):
    code: str
    section: str
    section_title: str
    title: str


class IfrsSeriesPoint(BaseModel):
    report_id: int
    fiscal_year: int
    period_type: str
    period_end: date | None = None
    value: float
