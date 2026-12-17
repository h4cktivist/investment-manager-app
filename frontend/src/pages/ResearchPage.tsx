import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'

import AssetCompare from '../components/AssetCompare'
import { PriceHistoryChart } from '../components/charts'
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorBox,
  Money,
  SegmentedControl,
  Spinner,
  StatTile,
  cx,
} from '../components/ui'
import { useResearch } from '../hooks/useApi'
import {
  api,
  qs,
  type AssetSearchResult,
  type IssuerCreditRatings,
  type ResearchBond,
  type ResearchDividends,
  type ResearchWindowReturns,
} from '../lib/api'
import {
  CLASS_LABELS,
  daysWord,
  fmtDate,
  fmtMonth,
  num,
  pct,
  pctRaw,
  realRate,
  rub,
  rubShort,
} from '../lib/format'

type PeriodKey = '1M' | '3M' | '6M' | '1Y' | '3Y' | '5Y'

const PERIODS: { value: PeriodKey; label: string; days: number }[] = [
  { value: '1M', label: '1М', days: 30 },
  { value: '3M', label: '3М', days: 91 },
  { value: '6M', label: '6М', days: 182 },
  { value: '1Y', label: '1Г', days: 365 },
  { value: '3Y', label: '3Г', days: 1095 },
  { value: '5Y', label: '5Л', days: 1826 },
]

const RETURN_ITEMS: { key: keyof ResearchWindowReturns; label: string }[] = [
  { key: 'week', label: '1 неделя' },
  { key: 'month', label: '1 месяц' },
  { key: 'quarter', label: '3 месяца' },
  { key: 'half_year', label: '6 месяцев' },
  { key: 'ytd', label: 'С начала года' },
  { key: 'year', label: '1 год' },
  { key: 'three_years', label: '3 года' },
]

const EXAMPLES = [
  { value: 'SBER', label: 'SBER — Сбербанк' },
  { value: 'GAZP', label: 'GAZP — Газпром' },
  { value: 'SU26238RMFS4', label: 'SU26238RMFS4 — ОФЗ 26238' },
]

const inputClass =
  'w-full rounded-md border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-muted focus:border-[var(--series-1)] focus:outline-none'

const ISIN_RE = /^[A-Z]{2}[A-Z0-9]{9}\d$/

/** ISIN уникален, поэтому его можно открывать сразу, без выбора из списка. */
function isIsin(value: string): boolean {
  return ISIN_RE.test(value.trim().toUpperCase())
}

/**
 * Обзор бумаги: поиск любого инструмента Мосбиржи и его параметры.
 *
 * Инструмент не обязан быть в портфеле — справочник и история подтягиваются
 * с ISS. Период графика переключается на клиенте, поэтому данные качаются
 * один раз — за пять лет.
 */
export default function ResearchPage() {
  const [params, setParams] = useSearchParams()
  const query = params.get('q')?.trim() ?? ''
  const [term, setTerm] = useState(query)
  const [period, setPeriod] = useState<PeriodKey>('1Y')
  const [compareOpen, setCompareOpen] = useState(false)
  const [compareSecid, setCompareSecid] = useState('')
  const [suggestOpen, setSuggestOpen] = useState(false)
  const [activeIndex, setActiveIndex] = useState(-1)
  const [notice, setNotice] = useState('')

  const { data, isLoading, isFetching, error } = useResearch(query)

  const searchTerm = term.trim()
  const { data: found = [], isFetching: searchFetching } = useQuery({
    queryKey: ['research-search', searchTerm],
    queryFn: () =>
      api.get<AssetSearchResult[]>(`/assets/search${qs({ q: searchTerm, limit: 20 })}`),
    enabled: suggestOpen && searchTerm.length >= 2,
    staleTime: 300_000,
  })

  const suggestions = useMemo(() => {
    const seen = new Set<string>()
    return found.filter((item) => {
      if (seen.has(item.secid)) return false
      seen.add(item.secid)
      return true
    })
  }, [found])

  useEffect(() => {
    setTerm(query)
    // новая бумага — старое сравнение к ней уже не относится
    setCompareSecid('')
    setSuggestOpen(false)
    setActiveIndex(-1)
    setNotice('')
  }, [query])

  // Полный ISIN уникален: открываем бумагу сразу, без выбора из списка.
  useEffect(() => {
    const code = term.trim().toUpperCase()
    if (!isIsin(code) || code === query) return
    setSuggestOpen(false)
    setNotice('')
    setParams({ q: code })
  }, [term, query, setParams])

  const chartPoints = useMemo(() => {
    if (!data?.points) return []
    const days = PERIODS.find((item) => item.value === period)?.days ?? 365
    const cutoff = Date.now() - days * 86_400_000
    return data.points.filter((point) => new Date(point.date).getTime() >= cutoff)
  }, [data, period])

  const openAsset = (value: string) => {
    const code = value.trim().toUpperCase()
    if (!code) return
    setTerm(code)
    setSuggestOpen(false)
    setActiveIndex(-1)
    setNotice('')
    setParams({ q: code })
  }

  const submit = () => {
    const code = term.trim().toUpperCase()
    if (!code) return
    if (isIsin(code)) {
      openAsset(code)
      return
    }
    const exact = suggestions.find(
      (item) =>
        item.secid.toUpperCase() === code ||
        (item.isin ?? '').toUpperCase() === code,
    )
    if (exact) {
      openAsset(exact.secid)
      return
    }
    // По названию не угадываем: показываем все совпадения и просим выбрать.
    setSuggestOpen(true)
    setNotice('Выберите подходящую бумагу из списка')
  }

  const change = (value: string) => {
    setTerm(value)
    setActiveIndex(-1)
    setNotice('')
    setSuggestOpen(true)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setSuggestOpen(true)
      setActiveIndex((index) => Math.min(index + 1, suggestions.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((index) => Math.max(index - 1, -1))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const item = activeIndex >= 0 ? suggestions[activeIndex] : undefined
      if (item) openAsset(item.secid)
      else submit()
    } else if (event.key === 'Escape') {
      setSuggestOpen(false)
      setActiveIndex(-1)
      setNotice('')
    }
  }

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold text-ink">Поиск активов</h1>
        <p className="text-2xs text-muted">
          Любой инструмент Мосбиржи по тикеру, названию или ISIN — даже если его ещё нет в
          портфеле. Кредитные рейтинги эмитента, сравнение с другой бумагой, корреляция и
          ковариация
        </p>
      </div>

      <Card bodyClassName="p-3">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            submit()
          }}
          className="flex flex-wrap items-start gap-2"
        >
          <div className="relative" style={{ minWidth: 240, flex: 1 }}>
            <input
              value={term}
              onChange={(event) => change(event.target.value)}
              onFocus={() => setSuggestOpen(true)}
              onBlur={(event) => {
                // клик по кнопке формы (например, «Найти») не должен
                // закрывать только что открытый список
                const next = event.relatedTarget as Node | null
                if (next && event.currentTarget.form?.contains(next)) return
                window.setTimeout(() => {
                  setSuggestOpen(false)
                  setActiveIndex(-1)
                  setNotice('')
                }, 150)
              }}
              onKeyDown={onKeyDown}
              placeholder="Тикер, название или ISIN — например, SBER, Газпром, RU0009029540"
              className={inputClass}
              aria-label="Поиск инструмента"
              autoComplete="off"
            />

            {suggestOpen && searchTerm.length >= 2 && !isIsin(searchTerm) && (
              <ul className="absolute z-30 mt-1 max-h-72 w-full overflow-y-auto rounded-md border border-line bg-surface shadow-lg">
                {suggestions.map((item, index) => (
                  <li key={item.secid}>
                    <button
                      type="button"
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => openAsset(item.secid)}
                      className={cx(
                        'flex w-full items-center justify-between gap-3 px-3 py-2 text-left',
                        index === activeIndex ? 'bg-raised' : 'hover:bg-raised',
                      )}
                    >
                      <span className="min-w-0">
                        <span className="block truncate text-xs text-ink">
                          {item.short_name ?? item.name ?? item.secid}
                        </span>
                        <span className="block truncate text-2xs text-muted">
                          {item.secid}
                          {item.isin ? ` · ${item.isin}` : ''}
                          {item.issuer ? ` · ${item.issuer}` : ''}
                        </span>
                      </span>
                      <span className="shrink-0 rounded border border-line px-1.5 py-0.5 text-2xs text-muted">
                        {CLASS_LABELS[item.asset_class] ?? item.asset_class}
                      </span>
                    </button>
                  </li>
                ))}
                {!suggestions.length && (
                  <li className="px-3 py-2 text-2xs text-muted">
                    {searchFetching ? 'Ищу на Мосбирже…' : 'Ничего не найдено'}
                  </li>
                )}
              </ul>
            )}
          </div>

          <Button type="submit" variant="primary" disabled={!term.trim() || isFetching}>
            {isFetching ? 'Ищу…' : 'Найти'}
          </Button>
        </form>

        <p className="mt-2 text-2xs text-muted">
          По названию покажем все совпадения — выберите нужную бумагу. ISIN уникален и
          открывается сразу.
        </p>
        {notice && <p className="mt-1 text-2xs text-ink-2">{notice}</p>}

        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <span className="text-2xs text-muted">Например:</span>
          {EXAMPLES.map((item) => (
            <button
              key={item.value}
              type="button"
              onClick={() => openAsset(item.value)}
              className="rounded-full border border-line px-2 py-0.5 text-2xs text-ink-2 hover:bg-raised hover:text-ink"
            >
              {item.label}
            </button>
          ))}
        </div>
      </Card>

      {!query ? (
        <Card>
          <EmptyState
            title="Найдите инструмент"
            hint="Работают тикер, полное или краткое название и ISIN. Для незаведённых бумаг история и справочник берутся напрямую с Московской биржи."
          />
        </Card>
      ) : isLoading ? (
        <Spinner label="Загружаю данные с Мосбиржи…" />
      ) : error ? (
        <ErrorBox error={error} />
      ) : data ? (
        <>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-semibold text-ink">
                  {data.short_name ?? data.name}
                </h2>
                <Badge tone="info">
                  {CLASS_LABELS[data.asset_class] ?? data.asset_class}
                </Badge>
                {data.in_portfolio && <Badge tone="good">в портфеле</Badge>}
                {!data.is_traded && <Badge tone="warn">не торгуется</Badge>}
                {data.is_custom && <Badge tone="info">свой</Badge>}
              </div>
              <p className="mt-0.5 text-2xs text-muted">
                {data.secid}
                {data.isin ? ` · ISIN ${data.isin}` : ''}
                {data.board ? ` · ${data.board}` : ''}
                {data.lot_size > 1 ? ` · лот ${data.lot_size}` : ''}
              </p>
              {data.issuer && (
                <p className="text-2xs text-muted">
                  Эмитент: {data.issuer}
                  {data.issuer_inn ? ` · ИНН ${data.issuer_inn}` : ''}
                </p>
              )}
            </div>
            <div className="text-right">
              <div className="tnum text-2xl font-semibold text-ink">{rub(data.last_price)}</div>
              <Money
                className="text-sm font-medium"
                value={data.change_pct}
                render={(value) => pct(value)}
              />
              <div className="text-2xs text-muted">
                {data.price_date ? `на ${fmtDate(data.price_date)}` : 'цена'}
                {data.price_source ? ` · ${data.price_source}` : ''}
                {data.bond?.clean_price_pct !== null && data.bond?.clean_price_pct !== undefined
                  ? ` · ${num(data.bond.clean_price_pct, 2)} % от номинала`
                  : ''}
              </div>
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <StatTile
              label="Волатильность"
              value={pct(data.stats.volatility)}
              hint="годовая, по дневным доходностям"
            />
            <StatTile
              label="Максимальная просадка"
              value={pct(data.stats.max_drawdown)}
              hint="от пика до дна за период"
            />
            <StatTile
              label="52 недели"
              value={`${num(data.stats.low_52w, 2)} – ${num(data.stats.high_52w, 2)}`}
              hint="минимум и максимум"
            />
            <StatTile
              label="Средний оборот"
              value={rubShort(data.stats.avg_turnover)}
              hint="в день за период"
            />
          </div>

          {data.ratings && <RatingsSection ratings={data.ratings} />}

          <Card
            title="Динамика цены"
            subtitle={
              data.stats.start && data.stats.end
                ? `История: ${fmtDate(data.stats.start)} – ${fmtDate(data.stats.end)} · ${data.stats.observations} торговых дней`
                : 'Дневные цены закрытия'
            }
            actions={
              <div className="flex flex-wrap items-center gap-2">
                <SegmentedControl
                  size="xs"
                  value={period}
                  onChange={setPeriod}
                  options={PERIODS.map((item) => ({ value: item.value, label: item.label }))}
                />
                <Button
                  variant={compareOpen ? 'primary' : 'ghost'}
                  onClick={() => setCompareOpen((open) => !open)}
                >
                  {compareOpen ? 'Скрыть сравнение' : 'Сравнить'}
                </Button>
              </div>
            }
          >
            <PriceHistoryChart points={chartPoints} bond={data.asset_class === 'BOND'} />
          </Card>

          {compareOpen && (
            <AssetCompare
              baseSecid={data.secid}
              baseName={data.short_name ?? data.name}
              period={period}
              value={compareSecid}
              onChange={setCompareSecid}
            />
          )}

          <Card title="Доходности за периоды" subtitle="Изменение цены без дивидендов и купонов">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
              {RETURN_ITEMS.map((item) => (
                <div key={item.key} className="rounded-md border border-line px-3 py-2">
                  <div className="text-2xs text-muted">{item.label}</div>
                  <div className="mt-0.5 text-sm font-semibold">
                    <Money
                      value={data.stats.returns[item.key]}
                      render={(value) => pct(value)}
                    />
                  </div>
                </div>
              ))}
            </div>
            <p className="mt-3 text-2xs text-muted">
              Диапазон за период: {num(data.stats.low, 2)} – {num(data.stats.high, 2)}
              {data.stats.annual_return !== null
                ? ` · среднегодовая доходность ${pct(data.stats.annual_return)}`
                : ''}
            </p>
          </Card>

          {data.bond && (
            <>
              <BondSection bond={data.bond} inflation={data.inflation} />
              <BondCashflowCalculator bond={data.bond} inflation={data.inflation} />
            </>
          )}

          {data.dividends && <DividendsSection dividends={data.dividends} />}

          <p className="text-2xs text-muted">
            Цены и параметры облигаций — Московская биржа (ISS), дивиденды — Smart-Lab
            {data.ratings ? ', кредитные рейтинги — Cashflow Pro' : ''}. Расчёты носят
            справочный характер.
          </p>
        </>
      ) : null}
    </div>
  )
}

function RatingsSection({ ratings }: { ratings: IssuerCreditRatings }) {
  const current = ratings.current ?? []
  const history = ratings.history ?? []

  return (
    <Card
      title="Кредитные рейтинги"
      subtitle={
        ratings.issuer
          ? `Эмитент: ${ratings.issuer} · оценки рейтинговых агентств`
          : 'Оценки рейтинговых агентств по эмитенту'
      }
      actions={
        ratings.url ? (
          <a
            href={ratings.url}
            target="_blank"
            rel="noreferrer"
            className="text-2xs text-muted hover:text-ink"
          >
            {ratings.source ?? 'Источник'} ↗
          </a>
        ) : undefined
      }
    >
      {current.length ? (
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
          {current.map((item) => (
            <div
              key={`${item.agency}-${item.date ?? ''}`}
              className="rounded border border-line px-3 py-2"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-2xs text-muted" title={item.agency}>
                  {item.agency}
                </span>
                <span className="shrink-0 text-2xs text-muted">
                  {fmtDate(item.date)}
                </span>
              </div>
              <div className="mt-1 flex flex-wrap items-baseline gap-2">
                <Badge tone={ratingTone(item.rating)}>{item.rating}</Badge>
                {item.outlook && (
                  <span className="text-2xs text-muted">{item.outlook}</span>
                )}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <p className="text-xs text-muted">Действующие рейтинги не найдены.</p>
      )}

      {history.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-2xs text-muted hover:text-ink">
            История изменений · {history.length}
          </summary>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full min-w-[420px] text-xs">
              <thead>
                <tr className="border-b border-line text-left text-2xs uppercase text-muted">
                  <th className="py-1.5 pr-3 font-medium">Дата</th>
                  <th className="py-1.5 pr-3 font-medium">Агентство</th>
                  <th className="py-1.5 pr-3 font-medium">Событие</th>
                  <th className="py-1.5 text-right font-medium">Рейтинг</th>
                </tr>
              </thead>
              <tbody>
                {history.map((item, index) => (
                  <tr
                    key={`${item.agency}-${item.date ?? ''}-${index}`}
                    className="border-b border-line/60"
                  >
                    <td className="tnum py-1.5 pr-3 text-ink-2">
                      {fmtDate(item.date)}
                    </td>
                    <td className="py-1.5 pr-3 text-ink-2">{item.agency}</td>
                    <td className="py-1.5 pr-3 text-ink-2">
                      {item.action ?? 'Изменение'}
                      {item.previous ? ` · было ${item.previous}` : ''}
                    </td>
                    <td className="tnum py-1.5 text-right font-medium text-ink">
                      {item.rating}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}

      <p className="mt-3 text-2xs text-muted">
        Рейтинг эмитента, а не отдельного выпуска. Источник:{' '}
        {ratings.source ?? 'открытые данные'}; агрегируются АКРА, Эксперт РА,
        НКР и НРА. Данные могут отставать от сайтов агентств.
      </p>
    </Card>
  )
}

function ratingTone(rating: string): 'good' | 'warn' | 'bad' | 'neutral' {
  const clean = rating
    .toUpperCase()
    .replace(/^RU/, '')
    .replace(/[^A-Z]/g, '')
  if (clean.startsWith('BBB') || clean.startsWith('A')) return 'good'
  if (clean.startsWith('BB') || clean.startsWith('B')) return 'warn'
  if (
    clean.startsWith('CCC') ||
    clean.startsWith('CC') ||
    clean.startsWith('C') ||
    clean.startsWith('D')
  ) {
    return 'bad'
  }
  return 'neutral'
}

/** Небольшая строка реальной доходности под номинальным значением. */
function RealRateLine({
  nominal,
  inflation,
}: {
  nominal: number | null
  inflation: number | null
}) {
  const real = realRate(nominal, inflation)
  if (real === null) return null
  return (
    <span className="block font-medium text-ink-2">реальная {pct(real)}</span>
  )
}

function BondSection({
  bond,
  inflation,
}: {
  bond: ResearchBond
  inflation: number | null
}) {
  return (
    <Card
      title="Параметры облигации"
      subtitle={
        inflation !== null
          ? `Доходности годовые, считаются от грязной цены — чистая цена плюс НКД · реальные — по Фишеру при инфляции ${pctRaw(inflation, 1)}`
          : 'Доходности годовые, считаются от грязной цены — чистая цена плюс НКД'
      }
    >
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label="Эффективная доходность"
          value={pct(bond.effective_yield)}
          hint={
            <>
              <RealRateLine nominal={bond.effective_yield} inflation={inflation} />
              <span className="mt-0.5 block">
                к погашению, с реинвестированием купонов
              </span>
            </>
          }
        />
        <StatTile
          label="Текущая доходность"
          value={pct(bond.current_yield)}
          hint={
            <>
              <RealRateLine nominal={bond.current_yield} inflation={inflation} />
              <span className="mt-0.5 block">годовой купон к чистой цене</span>
            </>
          }
        />
        <StatTile
          label="Простая доходность"
          value={pct(bond.simple_yield)}
          hint={
            <>
              <RealRateLine nominal={bond.simple_yield} inflation={inflation} />
              <span className="mt-0.5 block">к погашению, без реинвестирования</span>
            </>
          }
        />
        <StatTile
          label="Дюрация Маколея"
          value={
            bond.macaulay_duration_years !== null
              ? `${num(bond.macaulay_duration_years, 2)} г.`
              : '—'
          }
          hint={bond.duration_days ? daysWord(bond.duration_days) : undefined}
        />
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label="Модифицированная дюрация"
          value={num(bond.modified_duration, 2)}
          hint={
            <>
              <span className="block">изменение цены на 1 п.п. доходности</span>
              {bond.dv01 !== null && (
                <span className="mt-0.5 block">
                  DV01 {rub(bond.dv01, 2)} на 1 б.п.
                </span>
              )}
            </>
          }
        />
        <StatTile
          label="Выпуклость"
          value={num(bond.convexity, 2)}
          hint="вторая производная цены по доходности"
        />
        <StatTile
          label="Z-Spread"
          value={pct(bond.z_spread)}
          hint={
            bond.z_spread_date
              ? `к кривой ОФЗ на ${fmtDate(bond.z_spread_date)}`
              : 'к кривой бескупонной доходности ОФЗ'
          }
        />
        {bond.oas !== null && (
          <StatTile
            label="OAS"
            value={pct(bond.oas)}
            hint={
              bond.offer_date
                ? `к оферте ${fmtDate(bond.offer_date)}`
                : 'option-adjusted spread'
            }
          />
        )}
        {bond.yield_to_amortization !== null && (
          <StatTile
            label="Доходность к амортизации"
            value={pct(bond.yield_to_amortization)}
            hint={
              <>
                <RealRateLine
                  nominal={bond.yield_to_amortization}
                  inflation={inflation}
                />
                {bond.amortization_date && (
                  <span className="mt-0.5 block">
                    погашение в {fmtDate(bond.amortization_date)}
                  </span>
                )}
              </>
            }
          />
        )}
      </div>

      <dl className="mt-4 grid gap-3 border-t border-line pt-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
        <Meta label="Чистая цена">
          {num(bond.clean_price_pct, 2)} % · {rub(bond.clean_price)}
        </Meta>
        <Meta label="НКД">{rub(bond.accrued_interest)}</Meta>
        <Meta label="Грязная цена">{rub(bond.dirty_price)}</Meta>
        <Meta label="Номинал">{rub(bond.face_value, 0)}</Meta>
        <Meta label="Купон">
          {bond.coupon_rate !== null ? pctRaw(bond.coupon_rate) : '—'}
          {bond.annual_coupon ? ` · ${rub(bond.annual_coupon)} в год` : ''}
          {bond.coupons_per_year ? ` · ${bond.coupons_per_year} раз в год` : ''}
        </Meta>
        <Meta label="Погашение">
          {bond.maturity_date ? (
            <>
              {fmtDate(bond.maturity_date)}
              {bond.days_to_maturity !== null ? ` · ${daysWord(bond.days_to_maturity)}` : ''}
            </>
          ) : (
            '—'
          )}
        </Meta>
        <Meta label="Оферта">{bond.offer_date ? fmtDate(bond.offer_date) : '—'}</Meta>
        {bond.yield_to_offer !== null && (
          <Meta label="Доходность к оферте">
            {pct(bond.yield_to_offer)}
            <RealRateLine nominal={bond.yield_to_offer} inflation={inflation} />
          </Meta>
        )}
        <Meta label="Ближайшая выплата">
          {bond.next_payment_date ? (
            <>
              {fmtDate(bond.next_payment_date)} · {rub(bond.next_payment_value)}
            </>
          ) : (
            '—'
          )}
        </Meta>
      </dl>
    </Card>
  )
}

/** «1 выплата», «4 выплаты», «11 выплат». */
function payoutsWord(count: number): string {
  const abs = count % 100
  const last = abs % 10
  if (abs > 10 && abs < 20) return `${count} выплат`
  if (last === 1) return `${count} выплата`
  if (last >= 2 && last <= 4) return `${count} выплаты`
  return `${count} выплат`
}

/**
 * Калькулятор денежного потока до покупки: во сколько обойдётся вход по
 * текущей грязной цене и сколько купонов придёт в ближайшие 12 месяцев.
 *
 * Цена, НКД и купоны в ответе — на одну бумагу, поэтому всё масштабируется
 * количеством. Доходность каждого купона — его доля в сумме сделки, а не
 * годовая ставка.
 */
function BondCashflowCalculator({
  bond,
  inflation,
}: {
  bond: ResearchBond
  inflation: number | null
}) {
  const [quantity, setQuantity] = useState('1')
  const qty = Math.max(0, Math.floor(Number(quantity) || 0))

  const dirty = bond.dirty_price
  const clean = bond.clean_price
  const accrued = bond.accrued_interest
  const tradeAmount = dirty !== null ? dirty * qty : null
  const cleanAmount = clean !== null ? clean * qty : null
  const accruedAmount = accrued !== null ? accrued * qty : null
  const annualCoupon =
    bond.annual_coupon !== null ? bond.annual_coupon * qty : null
  const annualYield =
    tradeAmount !== null && tradeAmount > 0 && annualCoupon !== null
      ? annualCoupon / tradeAmount
      : null

  const calendar = useMemo(
    () =>
      [...(bond.coupon_calendar ?? [])].sort((a, b) =>
        a.date.localeCompare(b.date),
      ),
    [bond.coupon_calendar],
  )
  const calendarTotal = calendar.reduce(
    (sum, coupon) => sum + coupon.value * qty,
    0,
  )

  const perYear = bond.coupons_per_year
  const frequency =
    perYear == null
      ? '—'
      : perYear === 1
        ? '1 раз в год'
        : perYear >= 2 && perYear <= 4
          ? `${perYear} раза в год`
          : `${perYear} раз в год`

  return (
    <Card
      title="Калькулятор денежного потока"
      subtitle="Сумма входа по рыночной цене с НКД и купоны, которые придут в ближайшие 12 месяцев"
    >
      <label className="block">
        <span className="text-2xs uppercase tracking-wide text-muted">
          Количество облигаций
        </span>
        <input
          type="number"
          min={1}
          step={1}
          inputMode="numeric"
          value={quantity}
          onChange={(event) => setQuantity(event.target.value)}
          onBlur={() => setQuantity(String(Math.max(1, qty)))}
          className={cx(inputClass, 'mt-1 max-w-[180px]')}
        />
      </label>

      <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label="Сумма сделки"
          value={rub(tradeAmount)}
          hint={
            cleanAmount !== null && accruedAmount !== null
              ? `${rub(cleanAmount)} + НКД ${rub(accruedAmount)}`
              : 'чистая цена плюс НКД'
          }
        />
        <StatTile
          label="Купон за 12 месяцев"
          value={rub(annualCoupon)}
          hint={calendar.length ? payoutsWord(calendar.length) : 'выплат нет'}
        />
        <StatTile
          label="Доходность к сумме сделки"
          value={pct(annualYield)}
          hint={
            <>
              <RealRateLine nominal={annualYield} inflation={inflation} />
              <span className="mt-0.5 block">годовой купон ÷ сумма сделки</span>
            </>
          }
        />
        <StatTile
          label="Частота купонов"
          value={frequency}
          hint={
            bond.coupon_period_days
              ? `каждые ${daysWord(bond.coupon_period_days)}`
              : undefined
          }
        />
      </div>

      {calendar.length ? (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[480px] text-xs">
            <thead>
              <tr className="border-b border-line text-left text-2xs uppercase text-muted">
                <th className="py-1.5 pr-3 font-medium">Месяц</th>
                <th className="py-1.5 pr-3 font-medium">Дата</th>
                <th className="py-1.5 pr-3 text-right font-medium">Купон</th>
                <th className="py-1.5 text-right font-medium">Доходность</th>
              </tr>
            </thead>
            <tbody>
              {calendar.map((coupon, index) => {
                const month = coupon.date.slice(0, 7)
                const previousMonth =
                  index > 0 ? calendar[index - 1].date.slice(0, 7) : null
                const newMonth = month !== previousMonth
                const couponYield =
                  dirty !== null && dirty > 0 ? coupon.value / dirty : null
                return (
                  <tr
                    key={`${coupon.date}-${index}`}
                    className={cx(
                      'border-b border-line/60',
                      newMonth && index > 0 && 'border-t border-line',
                    )}
                  >
                    <td className="py-1.5 pr-3 text-ink-2">
                      {newMonth ? fmtMonth(month) : ''}
                    </td>
                    <td className="tnum py-1.5 pr-3 text-ink-2">
                      {fmtDate(coupon.date)}
                    </td>
                    <td className="tnum py-1.5 pr-3 text-right font-medium text-ink">
                      <span className="inline-flex items-center gap-1.5">
                        {rub(coupon.value * qty)}
                        {coupon.is_forecast && <Badge tone="warn">оценка</Badge>}
                      </span>
                    </td>
                    <td className="tnum py-1.5 text-right text-ink">
                      {pct(couponYield)}
                    </td>
                  </tr>
                )
              })}
            </tbody>
            <tfoot>
              <tr className="border-t border-line font-semibold text-ink">
                <td colSpan={2} className="py-1.5 pr-3">
                  Итого за 12 месяцев
                </td>
                <td className="tnum py-1.5 pr-3 text-right">
                  {rub(calendarTotal)}
                </td>
                <td className="tnum py-1.5 text-right">
                  {tradeAmount !== null && tradeAmount > 0
                    ? pct(calendarTotal / tradeAmount)
                    : '—'}
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      ) : (
        <p className="mt-4 text-xs text-muted">
          В ближайшие 12 месяцев купонов нет — возможно, это дисконтная бумага
          или будущие купоны ещё не объявлены.
        </p>
      )}

      <p className="mt-2 text-2xs text-muted">
        Сумма сделки — чистая цена плюс НКД на текущий момент. Доходность купона
        показывает его долю в сумме сделки, а не годовую ставку. При покупке в
        другой день цена и НКД изменятся.
      </p>
    </Card>
  )
}

function DividendsSection({ dividends }: { dividends: ResearchDividends }) {
  const now = Date.now()
  return (
    <Card
      title="Дивиденды"
      subtitle="Выплаты на одну акцию и доходность за последние 12 месяцев"
    >
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile
          label="Дивиденды за 12 месяцев"
          value={rub(dividends.ttm)}
          hint="сумма выплат на акцию"
        />
        <StatTile
          label="Дивидендная доходность"
          value={pct(dividends.yield_ttm)}
          hint="TTM к текущей цене"
        />
        <StatTile
          label="Последняя выплата"
          value={rub(dividends.last_value)}
          hint={
            dividends.last_record_date
              ? `отсечка ${fmtDate(dividends.last_record_date)}`
              : undefined
          }
        />
      </div>

      {dividends.items.length ? (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[360px] text-xs">
            <thead>
              <tr className="border-b border-line text-left text-2xs uppercase text-muted">
                <th className="py-1.5 pr-3 font-medium">Дата отсечки</th>
                <th className="py-1.5 text-right font-medium">На акцию</th>
              </tr>
            </thead>
            <tbody>
              {dividends.items.map((item) => {
                const future = new Date(item.record_date).getTime() > now
                return (
                  <tr key={item.record_date} className="border-b border-line/60">
                    <td className="py-1.5 pr-3">
                      <span className="inline-flex items-center gap-1.5 text-ink-2">
                        {fmtDate(item.record_date)}
                        {future && <Badge tone="info">план</Badge>}
                      </span>
                    </td>
                    <td className="tnum py-1.5 text-right font-medium text-ink">
                      {rub(item.value)}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="mt-4 text-xs text-muted">
          История выплат не найдена — возможно, эмитент не платит дивиденды или данные недоступны.
        </p>
      )}
    </Card>
  )
}

function Meta({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-2xs uppercase tracking-wide text-muted">{label}</dt>
      <dd className="mt-0.5 text-ink">{children}</dd>
    </div>
  )
}
