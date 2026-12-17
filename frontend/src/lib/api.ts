const BASE = '/api'

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') detail = body.detail
      else if (Array.isArray(body.detail)) detail = body.detail.map((d: any) => d.msg).join('; ')
    } catch {
      /* тело не JSON — оставляем статус */
    }
    throw new ApiError(detail, res.status)
  }
  if (res.status === 204) return undefined as T
  return res.json()
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) }),
  postForm: <T>(path: string, form: FormData) =>
    request<T>(path, { method: 'POST', body: form }),
  patch: <T>(path: string, body: unknown) =>
    request<T>(path, { method: 'PATCH', body: JSON.stringify(body) }),
  del: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
}

export function qs(params: Record<string, unknown>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    if (Array.isArray(value)) value.forEach((v) => search.append(key, String(v)))
    else search.append(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

// ----------------------------------------------------------------- типы

export interface Portfolio {
  id: number
  name: string
  kind: string
  base_currency: string
  broker: string | null
  opened_at: string | null
  note: string | null
  is_archived: boolean
  total_value: number
  total_pnl: number
  total_pnl_pct: number | null
  day_change: number
  positions_count: number
}

export interface Summary {
  market_value: number
  cash: number
  total_value: number
  cost_basis: number
  net_invested: number
  unrealized_pnl: number
  unrealized_pnl_pct: number | null
  realized_pnl: number
  dividends: number
  coupons: number
  interest: number
  amortization: number
  income: number
  fees: number
  taxes: number
  total_pnl: number
  total_pnl_pct: number | null
  day_change: number
  positions_count: number
  first_transaction: string | null
}

export interface AssetQuote {
  secid: string
  name: string | null
  asset_class: string
  is_bond: boolean
  /** чистая цена за единицу, рубли */
  price: number | null
  /** НКД за единицу, рубли */
  accrued_interest: number | null
  as_of: string | null
  source: string | null
}

export interface Position {
  asset_id: number
  secid: string
  name: string
  full_name: string
  asset_class: string
  asset_class_label: string
  currency: string
  is_open: boolean
  quantity: number
  lot_size: number
  avg_price: number
  avg_clean_price: number
  last_price: number
  clean_price: number
  accrued_interest: number
  cost_basis: number
  market_value: number
  unrealized_pnl: number
  unrealized_pnl_pct: number | null
  realized_pnl: number
  dividends: number
  coupons: number
  amortization: number
  income: number
  fees: number
  taxes: number
  /** результат по цене: реализованный + текущий, без комиссий и НКД */
  price_pnl: number
  /** НКД, уплаченный при покупках */
  accrued_paid: number
  /** НКД, полученный при продажах */
  accrued_received: number
  /** НКД нетто: текущий − уплаченный + полученный */
  nkd_net: number
  /** себестоимость всех покупок с комиссиями и НКД */
  cost_invested: number
  total_pnl: number
  day_change: number
  day_change_pct: number | null
  quote_updated_at: string | null
  quote_delayed: boolean | null
  has_market_price: boolean
  maturity_date: string | null
  first_trade: string | null
  is_custom: boolean
  weight: number
}

export interface AllocationSlice {
  key: string
  label: string
  value: number
  weight: number
  asset_class?: string
}

export interface Allocation {
  by_class: AllocationSlice[]
  by_asset: AllocationSlice[]
  total: number
}

export interface PerfPoint {
  date: string
  value: number
  cash: number
  total: number
  invested: number
  return_pct: number
  flow: number
}

export interface BenchmarkSeries {
  code: string
  name: string
  kind: string
  total_return_pct: number | null
  points: { date: string; return_pct: number }[]
}

export interface Performance {
  period: string
  start?: string
  end?: string
  points: PerfPoint[]
  benchmarks: BenchmarkSeries[]
  portfolio_return_pct?: number
}

export interface Metrics {
  available: boolean
  reason?: string
  period?: string
  start?: string | null
  end?: string | null
  days?: number
  observations?: number
  twr?: number
  /** null на окне короче месяца — приводить к году бессмысленно */
  twr_annual?: number | null
  xirr?: number | null
  volatility?: number
  max_drawdown?: number
  max_drawdown_start?: string | null
  max_drawdown_end?: string | null
  max_drawdown_days?: number | null
  /** исторический VaR/ES; отрицательные значения — убыток */
  var_95_daily?: number | null
  es_95_daily?: number | null
  var_99_daily?: number | null
  es_99_daily?: number | null
  var_95_annual?: number | null
  es_95_annual?: number | null
  var_99_annual?: number | null
  es_99_annual?: number | null
  worst_day?: number | null
  worst_day_date?: string | null
  best_day?: number | null
  best_day_date?: string | null
  sharpe?: number | null
  sortino?: number | null
  calmar?: number | null
  beta?: number | null
  alpha?: number | null
  correlation?: number | null
  benchmark_code?: string | null
  benchmark_name?: string | null
  benchmark_return?: number | null
  excess_return?: number | null
  risk_free_rate?: number
}

export interface MonteCarloPoint {
  day: number
  date: string
  /** юбилейные квантили стоимости портфеля по всем сценариям */
  p5: number
  p25: number
  p50: number
  p75: number
  p95: number
  mean: number
}

export interface MonteCarloFinal {
  p5: number
  p25: number
  p50: number
  p75: number
  p95: number
  mean: number
  min: number
  max: number
}

export interface MonteCarlo {
  available: boolean
  reason?: string
  period?: string
  horizon?: string
  horizon_days?: number
  simulations?: number
  observations?: number
  method?: string
  start?: string
  end?: string
  initial_value?: number
  /** годовая волатильность, доля */
  annual_volatility?: number
  probability_of_loss?: number
  probability_of_loss_10?: number
  /** убыток на горизонте, рубли: 95% сценариев не хуже этой границы */
  var_95?: number
  var_95_pct?: number
  es_95?: number
  es_95_pct?: number
  expected_return?: number
  median_return?: number
  final?: MonteCarloFinal
  returns?: MonteCarloFinal
  points?: MonteCarloPoint[]
}

export interface CorrelationAsset {
  asset_id: number
  secid: string
  name: string
  asset_class: string
  asset_class_label: string
  /** доля в рыночной стоимости открытых позиций */
  weight: number
  market_value: number
  observations: number
  /** годовая волатильность, доля */
  volatility: number
}

export interface CointegrationResult {
  method: string
  observations: number
  /** число лагов ADF, выбранное по AIC */
  lag: number
  /** коэффициенты регрессии лог-цен: log(left) = alpha + beta·log(right) */
  alpha: number
  beta: number
  /** t-статистика ADF по остаткам; меньше критического — коинтеграция есть */
  statistic: number
  critical_1: number
  critical_5: number
  critical_10: number
  /** значимость на уровне 5 % */
  is_cointegrated: boolean
  /** 99 / 95 / 90 или null, если гипотеза не отвергается */
  confidence: number | null
  /** полураспад спреда в торговых днях, если связь значима */
  half_life: number | null
}

export interface CorrelationPair {
  i: number
  j: number
  correlation: number
  /** дневная ковариация доходностей, доли² */
  covariance: number
  covariance_annual: number
  /** то же в процентах в квадрате — так понятнее на экране */
  covariance_pct2: number
  covariance_annual_pct2: number
  observations: number
  start: string
  end: string
  /** null — данных меньше 60 или остатки не проверялись */
  cointegration?: CointegrationResult | null
}

export interface CorrelationMatrix {
  available: boolean
  reason?: string
  period?: string
  start?: string
  end?: string
  method?: string
  assets?: CorrelationAsset[]
  /** null — по паре слишком мало общих наблюдений */
  correlation?: (number | null)[][]
  pairs?: CorrelationPair[]
  total_assets?: number
  truncated?: boolean
  excluded_no_history?: number
  min_observations?: number
}

export interface CorrelationPairAsset {
  secid: string
  name: string
  asset_class: string
  asset_class_label: string
  /** число дневных доходностей за период */
  observations: number
  /** годовая волатильность, доля */
  volatility: number
  first: string | null
  last: string | null
}

export interface CorrelationPairPoint {
  date: string
  /** Цена закрытия первой бумаги на общую дату */
  left: number
  /** Цена закрытия второй бумаги на общую дату */
  right: number
}

export interface CorrelationPairResult {
  available: boolean
  reason?: string
  period?: string
  /** начало и конец общей истории пары */
  start?: string
  end?: string
  requested_start?: string | null
  method?: string
  left?: CorrelationPairAsset
  right?: CorrelationPairAsset
  correlation?: number
  covariance?: number
  covariance_annual?: number
  covariance_pct2?: number
  covariance_annual_pct2?: number
  observations?: number
  min_observations?: number
  /** тест Энгла–Грейнджера по лог-ценам; null — мало общих наблюдений */
  cointegration?: CointegrationResult | null
  /** цены обеих бумаг на общей сетке дат — для графика сравнения */
  series?: CorrelationPairPoint[]
}

export interface BondItem {
  asset_id: number
  secid: string
  name: string
  quantity: number
  face_value: number
  clean_price: number
  clean_price_pct: number | null
  accrued_interest: number
  dirty_price: number
  market_value: number
  avg_price: number
  current_yield: number | null
  simple_yield: number | null
  effective_yield: number | null
  macaulay_duration_years: number | null
  duration_days: number | null
  modified_duration: number | null
  days_to_maturity: number | null
  maturity_date: string | null
  offer_date: string | null
  coupon_rate: number | null
  annual_coupon: number | null
  coupons_per_year: number | null
  coupon_period_days: number | null
  is_estimate: boolean
  next_payment_date: string | null
  next_payment_value: number | null
  unrealized_pnl: number
  /** результат по цене: реализованный + текущий, без комиссий и НКД */
  price_pnl: number
  /** купоны и амортизация */
  income: number
  fees: number
  /** НКД нетто: текущий − уплаченный + полученный */
  nkd_net: number
  /** себестоимость всех покупок с комиссиями и НКД */
  cost_invested: number
  total_pnl: number
  total_pnl_pct: number | null
}

export interface BondsResponse {
  items: BondItem[]
  summary: {
    market_value: number
    weighted_effective_yield: number | null
    weighted_current_yield: number | null
    weighted_duration_years: number | null
    weighted_duration_days: number | null
    weighted_modified_duration: number | null
    /** изменение стоимости портфеля при сдвиге доходности на 1 б.п., ₽ */
    dv01: number | null
    positions: number
  }
}

export interface CalendarItem {
  asset_id: number
  secid: string
  name: string
  asset_class: string
  kind: string
  payment_date: string
  record_date: string | null
  value_per_unit: number
  quantity: number
  amount: number
  currency: string
  is_forecast: boolean
  is_paid: boolean
  note: string | null
}

export interface CalendarResponse {
  date_from: string
  date_to: string
  items: CalendarItem[]
  by_month: { month: string; amount: number; count: number }[]
  total_amount: number
  next_payment: CalendarItem | null
}

export interface BookedPayment {
  created: boolean
  transaction_id: number | null
  portfolio_id: number
  portfolio_name: string
  quantity: number
  amount: number
  tax: number
}

export interface BookPaymentResult {
  asset_id: number
  secid: string
  kind: string
  payment_date: string
  items: BookedPayment[]
}

export interface Transaction {
  id: number
  portfolio_id: number
  portfolio_name: string | null
  asset_id: number | null
  secid: string | null
  asset_name: string | null
  asset_class: string | null
  type: string
  executed_at: string
  price: number
  quantity: number
  amount: number
  fee: number
  tax: number
  accrued_interest: number
  currency: string
  note: string | null
  source: string
  do_not_adjust_cash: boolean
}

export interface PassiveIncomeAsset {
  asset_id: number
  secid: string
  name: string
  asset_class: string
  amount: number
  payments: number
  is_forecast: boolean
  market_value: number
  yield_on_position: number | null
  share: number
}

export interface PassiveIncome {
  horizon_months: number
  date_from: string
  date_to: string
  /** купоны + дивиденды + доход по кастомным активам, без возврата тела долга */
  total: number
  coupons: number
  dividends: number
  other_income: number
  /** амортизации и погашения — возврат вложенного, не доход */
  principal_repayments: number
  per_month: number
  payments_count: number
  market_value: number
  cost_basis: number
  yield_on_market: number | null
  yield_on_cost: number | null
  forecast_amount: number
  forecast_share: number
  by_month: { month: string; amount: number; count: number }[]
  top_assets: PassiveIncomeAsset[]
}

export interface TransactionPageResponse {
  items: Transaction[]
  total: number
  limit: number
  offset: number
}

export interface MacroKeyRate {
  value: number
  /** дата, с которой действует ставка */
  date: string
  /** дата последних данных ЦБ */
  as_of: string | null
  previous: number | null
  change: number | null
}

export interface MacroInflation {
  value: number
  /** YYYY-MM */
  date: string
  target: number | null
  previous: number | null
}

export interface MacroMonthlyInflation {
  value: number
  /** YYYY-MM; null, если дату не удалось разобрать */
  date: string | null
  seasonally_adjusted: boolean
}

export interface MacroOfz {
  tenor: number
  value: number
  date: string
  curve: { tenor: number; value: number }[]
}

export interface Macro {
  available: boolean
  disabled?: boolean
  updated_at?: string
  key_rate: MacroKeyRate | null
  inflation: MacroInflation | null
  inflation_monthly: MacroMonthlyInflation | null
  ofz: MacroOfz | null
  sources: string[]
  notes: string[]
}

export interface Dashboard {
  summary: Summary
  allocation: Allocation
  positions: Position[]
  performance: Performance
  metrics: Metrics
  passive_income: PassiveIncome
  income_months: { month: string; amount: number }[]
  upcoming_payments: CalendarItem[]
  upcoming_total: number
  risk_free_rate: number
  macro: Macro
}

export interface Asset {
  id: number
  secid: string
  name: string
  short_name: string | null
  asset_class: string
  currency: string
  isin: string | null
  lot_size: number
  face_value: number | null
  coupon_rate: number | null
  maturity_date: string | null
  offer_date: string | null
  is_custom: boolean
  annual_rate: number | null
  payout_frequency: string | null
  manual_price: number | null
  capitalization: boolean
  start_date: string | null
  end_date: string | null
  is_active: boolean
  issuer_id: number | null
}

export interface AssetSearchResult {
  secid: string
  name: string | null
  short_name: string | null
  isin: string | null
  asset_class: string
  board: string | null
  in_portfolio: boolean
  issuer: string | null
  issuer_inn: string | null
}

// ------------------------------------------------------------ обзор бумаги

export interface ResearchPoint {
  date: string
  /** Цена закрытия за единицу, валюта инструмента */
  close: number
  /** Для облигаций — цена в процентах от номинала */
  close_pct: number | null
  accrued_interest: number | null
  volume: number | null
}

export interface ResearchWindowReturns {
  week: number | null
  month: number | null
  quarter: number | null
  half_year: number | null
  ytd: number | null
  year: number | null
  three_years: number | null
}

export interface ResearchStats {
  observations: number
  start: string | null
  end: string | null
  first: number | null
  last: number | null
  high: number | null
  low: number | null
  high_52w: number | null
  low_52w: number | null
  /** Годовая волатильность, доля */
  volatility: number | null
  /** Максимальная просадка, доля */
  max_drawdown: number | null
  total_return: number | null
  annual_return: number | null
  avg_turnover: number | null
  returns: ResearchWindowReturns
}

export interface ResearchPayment {
  date: string
  kind: string
  value: number
  is_forecast: boolean
}

export interface ResearchCoupon {
  date: string
  value: number
  is_forecast: boolean
}

export interface ResearchBond {
  clean_price: number | null
  clean_price_pct: number | null
  accrued_interest: number | null
  dirty_price: number | null
  face_value: number | null
  current_yield: number | null
  simple_yield: number | null
  effective_yield: number | null
  macaulay_duration_years: number | null
  duration_days: number | null
  modified_duration: number | null
  /** изменение цены одной бумаги при сдвиге доходности на 1 б.п., ₽ */
  dv01: number | null
  convexity: number | null
  /** Z-спред к кривой бескупонной доходности ОФЗ */
  z_spread: number | null
  z_spread_date: string | null
  yield_to_offer: number | null
  /** Option-adjusted spread при исполнении оферты */
  oas: number | null
  yield_to_amortization: number | null
  amortization_date: string | null
  days_to_maturity: number | null
  maturity_date: string | null
  offer_date: string | null
  coupon_rate: number | null
  annual_coupon: number | null
  coupons_per_year: number | null
  coupon_period_days: number | null
  next_payment_date: string | null
  next_payment_value: number | null
  total_future_cash: number | null
  is_estimate: boolean
  payments: ResearchPayment[]
  /** Купоны на ближайшие 12 месяцев, на одну бумагу */
  coupon_calendar: ResearchCoupon[]
}

export interface ResearchDividend {
  record_date: string
  value: number
  currency: string | null
}

export interface ResearchDividends {
  ttm: number | null
  yield_ttm: number | null
  last_value: number | null
  last_record_date: string | null
  items: ResearchDividend[]
}

export interface CreditRatingEntry {
  agency: string
  rating: string
  /** Прогноз агентства */
  outlook: string | null
  /** Дата решения */
  date: string | null
  /** Событие в истории */
  action: string | null
  /** Предыдущий рейтинг */
  previous: string | null
}

export interface IssuerCreditRatings {
  issuer: string | null
  inn: string | null
  source: string | null
  url: string | null
  current: CreditRatingEntry[]
  history: CreditRatingEntry[]
}

export interface AssetResearch {
  secid: string
  name: string
  short_name: string | null
  isin: string | null
  asset_class: string
  currency: string
  engine: string | null
  market: string | null
  board: string | null
  lot_size: number
  is_traded: boolean
  is_custom: boolean
  in_portfolio: boolean
  asset_id: number | null
  issuer_id: number | null
  issuer: string | null
  issuer_inn: string | null
  face_value: number | null
  coupon_rate: number | null
  maturity_date: string | null
  offer_date: string | null
  last_price: number | null
  prev_close: number | null
  change_pct: number | null
  price_date: string | null
  price_source: string | null
  /** Годовая инфляция, % */
  inflation: number | null
  stats: ResearchStats
  bond: ResearchBond | null
  dividends: ResearchDividends | null
  ratings: IssuerCreditRatings | null
  points: ResearchPoint[]
}

export interface ImportPreviewRow {
  line: number
  event: string
  type: string
  executed_at: string
  symbol: string | null
  price: number
  quantity: number
  amount: number
  fee: number
  accrued_interest: number
  currency: string
  note: string | null
  warnings: string[]
  amount_rule: string | null
  external_id: string
  is_duplicate: boolean
}

export interface ImportPreview {
  filename: string
  total_lines: number
  parsed: number
  errors: { line: number; error: string; raw?: string }[]
  duplicates: number
  new_symbols: string[]
  known_symbols: string[]
  rows: ImportPreviewRow[]
  summary: Record<string, number>
}

// ---------------------------------------------------------------- опционы

export interface OptionQuoteInfo {
  secid: string
  bid: number | null
  ask: number | null
  last: number | null
  prev_settle: number | null
  mid: number | null
  iv: number | null
  open_interest: number
  lotsize: number | null
  premium_rub: number | null
}

export interface OptionScannerItem {
  underlying: string
  asset_code: string
  spot: number
  expiry: string
  days: number
  strike: number
  atm_iv: number
  iv_source: 'moex' | 'bs'
  call: OptionQuoteInfo | null
  put: OptionQuoteInfo | null
  open_interest: number
  call_yield: number | null
  put_yield: number | null
  call_premium_rub: number | null
  put_premium_rub: number | null
}

export interface OptionsScanResponse {
  as_of: string
  source: string
  risk_free_rate: number
  items: OptionScannerItem[]
  notes: string[]
}

export interface OptionExpiry {
  date: string
  days: number
  strikes: number
  options: number
}

export interface OptionAssetItem {
  underlying: string
  asset_code: string
  spot: number
  expiries: OptionExpiry[]
}

export interface OptionsAssetsResponse {
  as_of: string
  source: string
  items: OptionAssetItem[]
  notes: string[]
}

export interface OptionChainStrike {
  strike: number
  call: OptionQuoteInfo | null
  put: OptionQuoteInfo | null
}

export interface OptionChain {
  underlying: string
  asset_code: string
  spot: number
  expiry: string
  days: number
  risk_free_rate: number
  strikes: OptionChainStrike[]
  as_of: string
  notes: string[]
}

export interface OptionLegInput {
  kind: 'stock' | 'call' | 'put'
  side: 'long' | 'short'
  quantity: number
  entry_price: number
  strike?: number | null
  expiry?: string | null
  iv?: number | null
  lotsize?: number | null
  secid?: string | null
  name?: string | null
}

export interface OptionRollInput {
  leg_index: number
  new_expiry: string
  new_strike: number
  new_price: number
  new_iv?: number | null
  new_lotsize?: number | null
  new_secid?: string | null
  close_price?: number | null
}

export interface OptionStrategyInput {
  underlying: string
  spot: number
  legs: OptionLegInput[]
  cash?: number | null
  roll?: OptionRollInput | null
}

export interface OptionLegInfo extends OptionLegInput {
  current_price: number | null
}

export interface OptionCurve {
  prices: number[]
  today: number[]
  mid: number[]
  expiry: number[]
  horizon_days: number
  spot: number
  breakevens: number[]
}

export interface OptionMetrics {
  net_premium: number
  option_value: number
  pnl_at_spot: number
  max_profit: number | null
  max_loss: number | null
  unbounded_profit: boolean
  unbounded_loss: boolean
}

export interface CoveredCallInfo {
  covered: boolean
  shares: number
  required_shares: number
  covered_contracts: number
  note: string
}

export interface CashSecuredPutInfo {
  secured: boolean | null
  cash: number | null
  required_cash: number
  shortfall: number
  note: string
}

export interface OptionClassification {
  name: string
  tags: string[]
  explanations: string[]
  covered_call: CoveredCallInfo | null
  cash_secured_put: CashSecuredPutInfo | null
}

export interface OptionRollResult {
  leg_index: number
  old: OptionLegInfo
  new: OptionLegInfo
  close_price: number
  realized_pnl: number
  net_credit: number
  before: OptionCurve
  after: OptionCurve
  before_metrics: OptionMetrics
  after_metrics: OptionMetrics
  change: {
    max_profit_delta: number | null
    max_loss_delta: number | null
    breakevens_before: number[]
    breakevens_after: number[]
  }
  notes: string[]
}

export interface OptionStrategy {
  available: boolean
  underlying: string
  spot: number
  risk_free_rate: number
  legs: OptionLegInfo[]
  curve: OptionCurve
  metrics: OptionMetrics
  classification: OptionClassification
  roll: OptionRollResult | null
  notes: string[]
  as_of: string
}

export interface OptionPortfolioPosition {
  secid: string
  name: string
  quantity: number
  lot_size: number
  has_options: boolean
  spot: number | null
}

export interface OptionCoveredCallRow {
  underlying: string
  name: string
  quantity: number
  spot: number
  expiry: string
  days: number
  strike: number
  secid: string
  lotsize: number
  contracts: number
  price: number
  premium_rub: number
  total_premium: number
  yield_pct: number
  annualized_pct: number
  iv: number | null
  open_interest: number
}

export interface OptionCashSecuredPutRow {
  underlying: string
  expiry: string
  days: number
  strike: number
  secid: string
  lotsize: number
  contracts: number
  required_cash: number
  price: number
  premium_rub: number
  total_premium: number
  yield_pct: number
  annualized_pct: number
  iv: number | null
  open_interest: number
}

export interface OptionsPortfolio {
  available: boolean
  reason?: string
  cash: number
  positions: OptionPortfolioPosition[]
  covered_calls: OptionCoveredCallRow[]
  cash_secured_puts: OptionCashSecuredPutRow[]
  notes: string[]
  as_of: string
}

// --------------------------------------------------------------------- МСФО

export type IfrsPeriodType = 'YEAR' | 'H1' | '9M' | 'Q1'

export interface IfrsAssetRef {
  id: number
  secid: string
  name: string
  short_name: string | null
  asset_class: string
}

export interface IfrsIssuer {
  id: number
  name: string
  inn: string | null
  note: string | null
  reports_count: number
  assets: IfrsAssetRef[]
}

export interface IfrsFigure {
  id: number | null
  metric: string
  section: string
  title: string
  value: number
  raw_value: string | null
  raw_label: string | null
  is_derived: boolean
}

export interface IfrsReport {
  id: number
  issuer_id: number
  issuer_name: string
  fiscal_year: number
  period_type: IfrsPeriodType
  period_start: string | null
  period_end: string | null
  currency: string
  scale: number
  filename: string
  file_format: string
  size_bytes: number
  status: 'PARSED' | 'PARTIAL' | string
  warnings: string[]
  figures_count: number
  note: string | null
  created_at: string
}

export interface IfrsReportDetail extends IfrsReport {
  figures: IfrsFigure[]
}

export interface IfrsMetric {
  code: string
  section: string
  section_title: string
  title: string
}

export interface IfrsSeriesPoint {
  report_id: number
  fiscal_year: number
  period_type: IfrsPeriodType
  period_end: string | null
  value: number
}
