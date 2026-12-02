import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  api,
  qs,
  type Allocation,
  type AssetResearch,
  type BookPaymentResult,
  type BondsResponse,
  type CalendarResponse,
  type CorrelationMatrix,
  type CorrelationPairResult,
  type Dashboard,
  type Metrics,
  type MonteCarlo,
  type OptionsAssetsResponse,
  type OptionsPortfolio,
  type OptionsScanResponse,
  type OptionChain,
  type OptionStrategy,
  type OptionStrategyInput,
  type Performance,
  type Position,
  type Summary,
} from '../lib/api'
import { useSelection } from '../lib/store'

/** Общий кусок ключа и query-строки: выбранные портфели. */
function useScope() {
  const { selected, period } = useSelection()
  return { selected, period, scope: qs({ portfolio_id: selected }) }
}

export function useDashboard() {
  const { selected, period } = useScope()
  return useQuery({
    queryKey: ['dashboard', selected, period],
    queryFn: () =>
      api.get<Dashboard>(
        `/portfolio/dashboard${qs({
          portfolio_id: selected,
          period,
          benchmark: ['IMOEX', 'RGBITR', 'RUCBTRNS'],
        })}`,
      ),
  })
}

export function useSummary() {
  const { selected, scope } = useScope()
  return useQuery({
    queryKey: ['summary', selected],
    queryFn: () => api.get<Summary>(`/portfolio/summary${scope}`),
  })
}

export function usePositions(includeClosed = false) {
  const { selected } = useScope()
  return useQuery({
    queryKey: ['positions', selected, includeClosed],
    queryFn: () =>
      api.get<Position[]>(
        `/portfolio/positions${qs({ portfolio_id: selected, include_closed: includeClosed })}`,
      ),
  })
}

export function useAllocation() {
  const { selected, scope } = useScope()
  return useQuery({
    queryKey: ['allocation', selected],
    queryFn: () => api.get<Allocation>(`/portfolio/allocation${scope}`),
  })
}

export function usePerformance(period: string, benchmarks: string[]) {
  const { selected } = useScope()
  return useQuery({
    queryKey: ['performance', selected, period, benchmarks],
    queryFn: () =>
      api.get<Performance>(
        `/portfolio/performance${qs({ portfolio_id: selected, period, benchmark: benchmarks })}`,
      ),
  })
}

export function useMetrics(period: string, benchmark = 'IMOEX', riskFree?: number) {
  const { selected } = useScope()
  return useQuery({
    queryKey: ['metrics', selected, period, benchmark, riskFree],
    queryFn: () =>
      api.get<Metrics>(
        `/portfolio/metrics${qs({ portfolio_id: selected, period, benchmark, risk_free: riskFree })}`,
      ),
  })
}

export function useCorrelationMatrix(period: string, maxAssets = 15) {
  const { selected } = useScope()
  return useQuery({
    queryKey: ['correlation', selected, period, maxAssets],
    queryFn: () =>
      api.get<CorrelationMatrix>(
        `/portfolio/correlation${qs({
          portfolio_id: selected,
          period,
          max_assets: maxAssets,
        })}`,
      ),
  })
}

/** Корреляция двух любых бумаг: не обязательно из портфеля. */
export function useCorrelationPair(left: string, right: string, period: string) {
  return useQuery({
    queryKey: ['correlation-pair', left, right, period],
    queryFn: () =>
      api.get<CorrelationPairResult>(
        `/portfolio/correlation/pair${qs({ left, right, period })}`,
      ),
    enabled: Boolean(left && right && left !== right),
  })
}

export function useMonteCarlo(period: string, horizon: string, simulations = 1000) {
  const { selected } = useScope()
  return useQuery({
    queryKey: ['monte-carlo', selected, period, horizon, simulations],
    queryFn: () =>
      api.get<MonteCarlo>(
        `/portfolio/monte-carlo${qs({
          portfolio_id: selected,
          period,
          horizon,
          simulations,
        })}`,
      ),
  })
}

export function useAllPeriodMetrics(benchmark = 'IMOEX') {
  const { selected } = useScope()
  return useQuery({
    queryKey: ['metrics-all', selected, benchmark],
    queryFn: () =>
      api.get<Record<string, Metrics>>(
        `/portfolio/metrics/all-periods${qs({ portfolio_id: selected, benchmark })}`,
      ),
  })
}

export function useBonds() {
  const { selected, scope } = useScope()
  return useQuery({
    queryKey: ['bonds', selected],
    queryFn: () => api.get<BondsResponse>(`/portfolio/bonds${scope}`),
  })
}

/**
 * Обзор любого инструмента по тикеру, названию или ISIN.
 *
 * Глубина истории фиксирована: страница качает три года и переключает
 * периоды на клиенте, чтобы не перезапрашивать данные при каждом клике.
 */
export function useResearch(query: string) {
  const code = query.trim()
  return useQuery({
    queryKey: ['research', code],
    queryFn: () =>
      api.get<AssetResearch>(`/assets/research${qs({ q: code, days: 1095 })}`),
    enabled: code.length >= 1,
    staleTime: 60_000,
    retry: false,
  })
}

export function useCalendar(dateFrom?: string, dateTo?: string) {
  const { selected } = useScope()
  return useQuery({
    queryKey: ['calendar', selected, dateFrom, dateTo],
    queryFn: () =>
      api.get<CalendarResponse>(
        `/calendar${qs({ portfolio_id: selected, date_from: dateFrom, date_to: dateTo })}`,
      ),
  })
}

export interface BookPaymentPayload {
  asset_id: number
  kind: string
  payment_date: string
  portfolio_ids?: number[]
}

/** Зачислить выплату из календаря в сделки. */
export function useBookPayment() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: BookPaymentPayload) =>
      api.post<BookPaymentResult>('/calendar/payments/book', payload),
    onSuccess: () => queryClient.invalidateQueries(),
  })
}

/** Досрочно запустить автозачисление наступивших выплат. */
export function useAutoPostPayments() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      api.post<{ posted: number; items: unknown[] }>('/calendar/payments/auto-post'),
    onSuccess: () => queryClient.invalidateQueries(),
  })
}

export function usePaymentsHistory() {
  const { selected, scope } = useScope()
  return useQuery({
    queryKey: ['payments-history', selected],
    queryFn: () =>
      api.get<{
        items: {
          id: number
          date: string
          type: string
          type_label: string
          secid: string | null
          name: string | null
          amount: number
          tax: number
          net: number
          currency: string
        }[]
        total: number
        by_month: { month: string; amount: number }[]
      }>(`/calendar/history${scope}`),
  })
}

/** Синхронизировать справочники, историю цен и купонные графики с Мосбиржи. */
export function useSyncAll() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      api.post('/sync', { with_history: true, with_schedule: true, with_benchmarks: true }),
    onSuccess: () => queryClient.invalidateQueries(),
  })
}

// ---------------------------------------------------------------- опционы

/** Сканер подразумеваемой волатильности по опционам на акции. */
export function useOptionsScan(params: {
  minDays: number
  maxDays: number
  minOi: number
  limit?: number
}) {
  return useQuery({
    queryKey: ['options-scan', params],
    queryFn: () =>
      api.get<OptionsScanResponse>(
        `/options/scan${qs({
          min_days: params.minDays,
          max_days: params.maxDays,
          min_oi: params.minOi,
          limit: params.limit,
        })}`,
      ),
  })
}

/** Бумаги, на которые есть опционы, и доступные серии. */
export function useOptionsAssets() {
  return useQuery({
    queryKey: ['options-assets'],
    queryFn: () => api.get<OptionsAssetsResponse>('/options/assets'),
    staleTime: 5 * 60_000,
  })
}

/** Цепочка страйков по бумаге и дате экспирации. */
export function useOptionsChain(underlying: string, expiry: string) {
  return useQuery({
    queryKey: ['options-chain', underlying, expiry],
    queryFn: () =>
      api.get<OptionChain>(`/options/chain${qs({ underlying, expiry })}`),
    enabled: Boolean(underlying && expiry),
  })
}

/** Расчёт P/L, классификации и ролла. Ключ включает всё тело запроса. */
export function useOptionsStrategy(body: OptionStrategyInput, enabled: boolean) {
  const { selected, scope } = useScope()
  return useQuery({
    queryKey: ['options-strategy', selected, body],
    queryFn: () => api.post<OptionStrategy>(`/options/strategy${scope}`, body),
    enabled,
    retry: false,
  })
}

/** Подсказки covered call / cash-secured put по выбранным портфелям. */
export function useOptionsPortfolio(
  params: {
    minDays: number
    maxDays: number
    limit?: number
  },
  enabled = true,
) {
  const { selected, scope } = useScope()
  const extra = qs({
    min_days: params.minDays,
    max_days: params.maxDays,
    limit: params.limit,
  })
  return useQuery({
    queryKey: ['options-portfolio', selected, params],
    queryFn: () =>
      api.get<OptionsPortfolio>(
        `/options/portfolio${scope}${scope ? '&' : '?'}${extra.slice(1)}`,
      ),
    enabled,
  })
}
