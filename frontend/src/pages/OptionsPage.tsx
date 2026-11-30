import { useEffect, useMemo, useState } from 'react'

import { OptionPayoffChart } from '../components/charts'
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorBox,
  SegmentedControl,
  Spinner,
  StatTile,
  cx,
} from '../components/ui'
import {
  useOptionsAssets,
  useOptionsChain,
  useOptionsPortfolio,
  useOptionsScan,
  useOptionsStrategy,
} from '../hooks/useApi'
import type {
  OptionChain,
  OptionChainStrike,
  OptionClassification,
  OptionLegInput,
  OptionMetrics,
  OptionQuoteInfo,
  OptionStrategy,
  OptionStrategyInput,
} from '../lib/api'
import { daysWord, fmtDate, num, pct, rub } from '../lib/format'

type Tab = 'scanner' | 'builder' | 'rolls' | 'portfolio'

const TABS: { value: Tab; label: string }[] = [
  { value: 'scanner', label: 'Сканер IV' },
  { value: 'builder', label: 'Конструктор' },
  { value: 'rolls', label: 'Роллы' },
  { value: 'portfolio', label: 'Портфель' },
]

const INPUT =
  'w-full rounded-md border border-line bg-surface px-2 py-1.5 text-xs text-ink placeholder:text-muted focus:border-[var(--series-1)] focus:outline-none'

const TAG_LABELS: Record<string, string> = {
  covered_call: 'covered call',
  partially_covered_call: 'partially covered call',
  naked_call: 'naked call',
  cash_secured_put: 'cash-secured put',
  unsecured_put: 'unsecured put',
  short_put: 'short put',
  collar: 'collar',
  straddle: 'straddle',
  strangle: 'strangle',
  bull_call_spread: 'bull call spread',
  bear_call_spread: 'bear call spread',
  bull_put_spread: 'bull put spread',
  bear_put_spread: 'bear put spread',
  stock: 'акция',
  long_call: 'long call',
  short_call: 'short call',
  long_put: 'long put',
  combination: 'комбинация',
}

const RISK_TAGS = new Set(['naked_call', 'unsecured_put', 'partially_covered_call'])

function tagTone(tag: string): 'good' | 'bad' | 'warn' | 'info' | 'neutral' {
  if (tag === 'covered_call' || tag === 'cash_secured_put') return 'good'
  if (RISK_TAGS.has(tag)) return 'bad'
  if (tag === 'collar' || tag.includes('spread') || tag === 'straddle' || tag === 'strangle') {
    return 'info'
  }
  return 'neutral'
}

function toNumber(raw: string): number {
  const value = Number(raw.replace(',', '.'))
  return Number.isFinite(value) ? value : 0
}

function priceOf(quote: OptionQuoteInfo | null): number | null {
  if (!quote) return null
  return quote.mid ?? quote.last ?? quote.bid ?? quote.ask ?? null
}

function optionLabel(kind: string): string {
  return kind === 'call' ? 'call' : 'put'
}

function sideLabel(side: string): string {
  return side === 'long' ? 'long' : 'short'
}

function moneyOrUnbounded(value: number | null, unbounded: boolean): string {
  if (unbounded) return 'не ограничена'
  return rub(value, 0)
}

function NumField({
  label,
  value,
  onChange,
  step = '1',
  min,
  hint,
}: {
  label: string
  value: string | number
  onChange: (raw: string) => void
  step?: string
  min?: number
  hint?: string
}) {
  return (
    <label className="block text-2xs text-muted">
      <span className="mb-1 block uppercase tracking-wide">{label}</span>
      <input
        type="number"
        step={step}
        min={min}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className={INPUT}
      />
      {hint && <span className="mt-0.5 block normal-case leading-snug text-muted">{hint}</span>}
    </label>
  )
}

function Notes({ items }: { items: string[] }) {
  if (!items.length) return null
  return (
    <ul className="mt-3 space-y-1 text-2xs text-muted">
      {items.map((item) => (
        <li key={item}>· {item}</li>
      ))}
    </ul>
  )
}

function QuoteCell({ quote }: { quote: OptionQuoteInfo | null }) {
  if (!quote) return <span className="text-muted">—</span>
  return (
    <div className="text-right">
      <div className="tnum text-ink">{rub(quote.mid, 2)}</div>
      <div className="tnum text-2xs text-muted">
        IV {pct(quote.iv)} · OI {num(quote.open_interest, 0)}
      </div>
    </div>
  )
}

function MetricsGrid({ metrics }: { metrics: OptionMetrics }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <StatTile
        label="Чистая премия"
        value={rub(metrics.net_premium, 0)}
        hint="получено (+) или уплачено (−) за опционы"
      />
      <StatTile
        label="Максимальная прибыль"
        value={moneyOrUnbounded(metrics.max_profit, metrics.unbounded_profit)}
        hint="по графику на дату экспирации"
      />
      <StatTile
        label="Максимальный убыток"
        value={moneyOrUnbounded(metrics.max_loss, metrics.unbounded_loss)}
        hint="по графику на дату экспирации"
      />
      <StatTile
        label="P/L при текущей цене"
        value={rub(metrics.pnl_at_spot, 0)}
        hint="если базовый актив останется на месте"
      />
    </div>
  )
}

function ClassificationView({ classification }: { classification: OptionClassification }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold text-ink">{classification.name}</span>
        {classification.tags.map((tag) => (
          <Badge key={tag} tone={tagTone(tag)}>
            {TAG_LABELS[tag] ?? tag}
          </Badge>
        ))}
      </div>
      {classification.explanations.map((text) => (
        <p key={text} className="text-xs text-ink-2">
          {text}
        </p>
      ))}
      {classification.covered_call && (
        <p className="text-2xs text-muted">
          Покрытие call-опционов: акций {num(classification.covered_call.shares, 0)}, нужно{' '}
          {num(classification.covered_call.required_shares, 0)}, покрыто контрактов{' '}
          {classification.covered_call.covered_contracts}.
        </p>
      )}
      {classification.cash_secured_put && (
        <p className="text-2xs text-muted">
          Обеспечение put-опционов: нужно {rub(classification.cash_secured_put.required_cash, 0)},
          свободно {rub(classification.cash_secured_put.cash, 0)}
          {classification.cash_secured_put.secured === null
            ? ' — свободные деньги не переданы.'
            : classification.cash_secured_put.secured
              ? ' — обеспечено.'
              : ` — не хватает ${rub(classification.cash_secured_put.shortfall, 0)}.`}
        </p>
      )}
    </div>
  )
}

function StrategyView({ strategy }: { strategy: OptionStrategy }) {
  const { curve, metrics } = strategy
  return (
    <div className="space-y-4">
      <ClassificationView classification={strategy.classification} />
      <MetricsGrid metrics={metrics} />
      <div className="flex flex-wrap gap-x-6 gap-y-1 text-2xs text-muted">
        <span>
          Безубыток:{' '}
          <span className="tnum font-medium text-ink">
            {curve.breakevens.length ? curve.breakevens.map((v) => rub(v, 2)).join(' · ') : '—'}
          </span>
        </span>
        <span>
          Стоимость опционов сейчас:{' '}
          <span className="tnum font-medium text-ink">{rub(metrics.option_value, 0)}</span>
        </span>
        <span>
          Спот: <span className="tnum font-medium text-ink">{rub(strategy.spot, 2)}</span>
        </span>
      </div>
      <div>
        <OptionPayoffChart curve={curve} />
        <p className="mt-2 text-2xs text-muted">
          Сплошная линия — P/L на экспирацию, вторая — через {curve.horizon_days} дн., пунктир —
          текущая модель. Вертикальные линии: текущая цена и безубыток.
        </p>
      </div>
      <Notes items={strategy.notes} />
    </div>
  )
}

// ------------------------------------------------------------------- сканер

function ScannerTab({ onOpen }: { onOpen: (underlying: string, expiry: string) => void }) {
  const [minDays, setMinDays] = useState(7)
  const [maxDays, setMaxDays] = useState(120)
  const [minOi, setMinOi] = useState(0)
  const { data, isLoading, error, refetch, isFetching } = useOptionsScan({
    minDays,
    maxDays,
    minOi,
    limit: 40,
  })

  return (
    <div className="space-y-4">
      <Card
        title="Где волатильность дороже"
        subtitle="ATM IV по ближайшей ликвидной серии каждой бумаги. IV считается по середине спреда."
      >
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <NumField label="Мин. дней" value={minDays} onChange={(v) => setMinDays(toNumber(v))} min={0} />
          <NumField label="Макс. дней" value={maxDays} onChange={(v) => setMaxDays(toNumber(v))} min={1} />
          <NumField label="Мин. открытый интерес" value={minOi} onChange={(v) => setMinOi(toNumber(v))} min={0} />
          <div className="flex items-end">
            <Button onClick={() => refetch()} disabled={isFetching}>
              {isFetching ? 'Обновляем…' : 'Обновить'}
            </Button>
          </div>
        </div>
      </Card>

      {isLoading && <Spinner label="Загружаем доску опционов Мосбиржи…" />}
      {error && <ErrorBox error={error} />}
      {data && data.items.length === 0 && (
        <Card>
          <EmptyState
            title="Подходящих серий нет"
            hint="Попробуйте расширить диапазон дней до экспирации или снизить минимальный открытый интерес."
          />
        </Card>
      )}
      {data && data.items.length > 0 && (
        <Card bodyClassName="p-0">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1080px] text-xs">
              <thead>
                <tr className="border-b border-line text-left text-2xs uppercase text-muted">
                  <th className="px-3 py-2 font-medium">Бумага</th>
                  <th className="px-3 py-2 text-right font-medium">Спот</th>
                  <th className="px-3 py-2 text-right font-medium">ATM страйк</th>
                  <th className="px-3 py-2 text-right font-medium">ATM IV</th>
                  <th className="px-3 py-2 text-right font-medium">Call</th>
                  <th className="px-3 py-2 text-right font-medium">Put</th>
                  <th className="px-3 py-2 text-right font-medium">Премия, ₽</th>
                  <th className="px-3 py-2 text-right font-medium">Экспирация</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {data.items.map((row) => (
                  <tr key={`${row.underlying}-${row.expiry}`} className="border-b border-line/60">
                    <td className="px-3 py-2">
                      <div className="font-medium text-ink">{row.underlying}</div>
                      <div className="text-2xs text-muted">
                        {row.asset_code} · OI {num(row.open_interest, 0)}
                      </div>
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{rub(row.spot, 2)}</td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{num(row.strike, 2)}</td>
                    <td className="tnum px-3 py-2 text-right font-semibold text-ink">
                      {pct(row.atm_iv)}
                      <div className="text-2xs font-normal text-muted">
                        {row.iv_source === 'moex' ? 'IV биржи' : 'IV по цене'}
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      <QuoteCell quote={row.call} />
                    </td>
                    <td className="px-3 py-2">
                      <QuoteCell quote={row.put} />
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">
                      {row.call_premium_rub !== null ? rub(row.call_premium_rub, 0) : '—'}
                      <div className="text-2xs text-muted">
                        put {row.put_premium_rub !== null ? rub(row.put_premium_rub, 0) : '—'}
                      </div>
                    </td>
                    <td className="px-3 py-2 text-right text-ink-2">
                      {fmtDate(row.expiry)}
                      <div className="text-2xs text-muted">{daysWord(row.days)}</div>
                    </td>
                    <td className="px-3 py-2 text-right">
                      <Button onClick={() => onOpen(row.underlying, row.expiry)}>Разобрать</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {data && (
        <div className="text-2xs text-muted">
          Источник: {data.source}. Данные на {fmtDate(data.as_of)}.
          <Notes items={data.notes} />
        </div>
      )}
    </div>
  )
}

// --------------------------------------------------------------- конструктор

function ChainTable({
  chain,
  onAdd,
}: {
  chain: OptionChain
  onAdd: (kind: 'call' | 'put', strike: number, quote: OptionQuoteInfo) => void
}) {
  const strikes = useMemo(() => {
    const sorted = [...chain.strikes].sort(
      (a, b) => Math.abs(a.strike - chain.spot) - Math.abs(b.strike - chain.spot),
    )
    return sorted.slice(0, 36).sort((a, b) => a.strike - b.strike)
  }, [chain])

  return (
    <div className="max-h-[420px] overflow-auto">
      <table className="w-full min-w-[720px] text-xs">
        <thead className="sticky top-0 bg-surface">
          <tr className="border-b border-line text-left text-2xs uppercase text-muted">
            <th className="px-3 py-2 font-medium">Страйк</th>
            <th className="px-3 py-2 text-right font-medium">Call</th>
            <th className="px-3 py-2" />
            <th className="px-3 py-2 text-right font-medium">Put</th>
            <th className="px-3 py-2" />
          </tr>
        </thead>
        <tbody>
          {strikes.map((row: OptionChainStrike) => {
            const near = Math.abs(row.strike / chain.spot - 1) < 0.02
            return (
              <tr
                key={row.strike}
                className={cx('border-b border-line/60', near && 'bg-raised/60')}
              >
                <td className="tnum px-3 py-1.5 text-ink">{num(row.strike, 2)}</td>
                <td className="px-3 py-1.5">
                  <QuoteCell quote={row.call} />
                </td>
                <td className="px-1 py-1.5 text-right">
                  {row.call && priceOf(row.call) !== null && (
                    <Button onClick={() => onAdd('call', row.strike, row.call!)}>+</Button>
                  )}
                </td>
                <td className="px-3 py-1.5">
                  <QuoteCell quote={row.put} />
                </td>
                <td className="px-1 py-1.5 text-right">
                  {row.put && priceOf(row.put) !== null && (
                    <Button onClick={() => onAdd('put', row.strike, row.put!)}>+</Button>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function BuilderTab({
  underlying,
  setUnderlying,
  expiry,
  setExpiry,
  legs,
  setLegs,
  setRollLegIndex,
  strategy,
}: {
  underlying: string
  setUnderlying: (value: string) => void
  expiry: string
  setExpiry: (value: string) => void
  legs: OptionLegInput[]
  setLegs: (update: (prev: OptionLegInput[]) => OptionLegInput[]) => void
  setRollLegIndex: (value: number) => void
  strategy: ReturnType<typeof useOptionsStrategy>
}) {
  const assets = useOptionsAssets()
  const assetList = assets.data?.items ?? []
  const asset = assetList.find((item) => item.underlying === underlying)
  const chain = useOptionsChain(underlying, expiry)
  const spot = chain.data?.spot ?? asset?.spot ?? 0

  const updateLeg = (index: number, patch: Partial<OptionLegInput>) => {
    setLegs((prev) => prev.map((leg, i) => (i === index ? { ...leg, ...patch } : leg)))
  }

  const addOption = (kind: 'call' | 'put', strike: number, quote: OptionQuoteInfo) => {
    const price = priceOf(quote)
    if (price === null) return
    setLegs((prev) => [
      ...prev,
      {
        kind,
        side: 'short',
        quantity: 1,
        entry_price: price,
        strike,
        expiry,
        iv: quote.iv,
        lotsize: quote.lotsize,
        secid: quote.secid,
        name: underlying,
      },
    ])
  }

  const addStock = () => {
    if (!spot) return
    setLegs((prev) => [
      ...prev,
      {
        kind: 'stock',
        side: 'long',
        quantity: 1,
        entry_price: spot,
        name: underlying,
      },
    ])
  }

  if (assets.isLoading) return <Spinner label="Загружаем список бумаг с опционами…" />
  if (assets.error) return <ErrorBox error={assets.error} />
  if (!assetList.length) {
    return (
      <Card>
        <EmptyState
          title="Опционы на акции не найдены"
          hint="Мосбиржа не отдала доску ROPD. Попробуйте обновить страницу позже."
        />
      </Card>
    )
  }

  return (
    <div className="space-y-4">
      <Card title="Позиция" subtitle="Выберите бумагу и серию, затем добавляйте ноги из цепочки.">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="block text-2xs text-muted">
            <span className="mb-1 block uppercase tracking-wide">Бумага</span>
            <select
              value={underlying}
              onChange={(event) => {
                setUnderlying(event.target.value)
                setRollLegIndex(-1)
                setLegs(() => [])
              }}
              className={INPUT}
            >
              {assetList.map((item) => (
                <option key={item.underlying} value={item.underlying}>
                  {item.underlying} — {rub(item.spot, 0)}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-2xs text-muted">
            <span className="mb-1 block uppercase tracking-wide">Экспирация</span>
            <select
              value={expiry}
              onChange={(event) => setExpiry(event.target.value)}
              className={INPUT}
            >
              {(asset?.expiries ?? []).map((item) => (
                <option key={item.date} value={item.date}>
                  {fmtDate(item.date)} · {daysWord(item.days)}
                </option>
              ))}
            </select>
          </label>
          <div className="flex items-end">
            <StatTile label="Спот" value={rub(spot, 2)} hint={`${underlying || '—'}`} />
          </div>
          <div className="flex items-end gap-2">
            <Button onClick={addStock} disabled={!spot}>
              + акция
            </Button>
            <Button onClick={() => setLegs(() => [])} disabled={!legs.length}>
              Сбросить
            </Button>
          </div>
        </div>

        {chain.isLoading && <Spinner label="Загружаем цепочку страйков…" />}
        {chain.error && <ErrorBox error={chain.error} />}
        {chain.data && (
          <>
            <p className="mt-4 text-2xs text-muted">
              Цепочка на {fmtDate(chain.data.expiry)} · {daysWord(chain.data.days)} · спот{' '}
              {rub(chain.data.spot, 2)}. Показаны 36 ближайших страйков.
            </p>
            <ChainTable chain={chain.data} onAdd={addOption} />
          </>
        )}
      </Card>

      <Card title="Ноги позиции" bodyClassName={legs.length ? 'p-0' : 'p-4'}>
        {legs.length === 0 ? (
          <EmptyState
            title="Ног пока нет"
            hint="Добавьте акцию и short call для covered call либо short put для cash-secured put. Можно собрать и произвольную комбинацию."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[900px] text-xs">
              <thead>
                <tr className="border-b border-line text-left text-2xs uppercase text-muted">
                  <th className="px-3 py-2 font-medium">Нога</th>
                  <th className="px-3 py-2 font-medium">Направление</th>
                  <th className="px-3 py-2 text-right font-medium">Кол-во</th>
                  <th className="px-3 py-2 text-right font-medium">Цена входа</th>
                  <th className="px-3 py-2 text-right font-medium">Страйк</th>
                  <th className="px-3 py-2 text-right font-medium">Экспирация</th>
                  <th className="px-3 py-2 text-right font-medium">IV</th>
                  <th className="px-3 py-2 text-right font-medium">Сейчас</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {legs.map((leg, index) => {
                  const info = strategy.data?.legs[index]
                  return (
                    <tr key={`${leg.kind}-${leg.secid ?? index}`} className="border-b border-line/60">
                      <td className="px-3 py-2">
                        <div className="font-medium text-ink">
                          {leg.kind === 'stock' ? leg.name ?? 'Акция' : optionLabel(leg.kind)}
                        </div>
                        <div className="text-2xs text-muted">{leg.secid ?? leg.name ?? '—'}</div>
                      </td>
                      <td className="px-3 py-2">
                        <Button
                          onClick={() =>
                            updateLeg(index, { side: leg.side === 'long' ? 'short' : 'long' })
                          }
                        >
                          {sideLabel(leg.side)}
                        </Button>
                      </td>
                      <td className="px-3 py-2 text-right">
                        <input
                          type="number"
                          min={0}
                          step="1"
                          value={leg.quantity}
                          onChange={(event) =>
                            updateLeg(index, { quantity: Math.max(toNumber(event.target.value), 0) })
                          }
                          className={cx(INPUT, 'w-20 text-right')}
                        />
                      </td>
                      <td className="px-3 py-2 text-right">
                        <input
                          type="number"
                          min={0}
                          step="0.01"
                          value={leg.entry_price}
                          onChange={(event) =>
                            updateLeg(index, {
                              entry_price: Math.max(toNumber(event.target.value), 0),
                            })
                          }
                          className={cx(INPUT, 'w-24 text-right')}
                        />
                      </td>
                      <td className="tnum px-3 py-2 text-right text-ink-2">
                        {leg.kind === 'stock' ? '—' : num(leg.strike, 2)}
                      </td>
                      <td className="px-3 py-2 text-right text-ink-2">
                        {leg.kind === 'stock' ? '—' : fmtDate(leg.expiry)}
                      </td>
                      <td className="tnum px-3 py-2 text-right text-ink-2">{pct(leg.iv)}</td>
                      <td className="tnum px-3 py-2 text-right text-ink-2">
                        {info?.current_price !== null && info?.current_price !== undefined
                          ? rub(info.current_price, 2)
                          : '—'}
                      </td>
                      <td className="px-3 py-2 text-right">
                        <Button
                          variant="danger"
                          onClick={() => {
                            setLegs((prev) => prev.filter((_, i) => i !== index))
                            setRollLegIndex(-1)
                          }}
                        >
                          Удалить
                        </Button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
            <p className="px-3 py-2 text-2xs text-muted">
              Акция задаётся в штуках, опцион — в контрактах. Размер лота подтягивается из карточки
              контракта ISS. Стоимость опциона указана за единицу базового актива.
            </p>
          </div>
        )}
      </Card>

      <Card title="Результат" subtitle="P/L в рублях на всю позицию, без комиссий и дивидендов.">
        {legs.length === 0 && <EmptyState title="Добавьте хотя бы одну ногу" />}
        {legs.length > 0 && strategy.isLoading && <Spinner label="Считаем P/L…" />}
        {legs.length > 0 && strategy.error && <ErrorBox error={strategy.error} />}
        {legs.length > 0 && strategy.data && <StrategyView strategy={strategy.data} />}
      </Card>
    </div>
  )
}

// -------------------------------------------------------------------- роллы

function RollsTab({
  legs,
  rollLegIndex,
  setRollLegIndex,
  rollForm,
  setRollForm,
  strategy,
}: {
  legs: OptionLegInput[]
  rollLegIndex: number
  setRollLegIndex: (value: number) => void
  rollForm: {
    expiry: string
    strike: string
    price: string
    ivPct: string
    closePrice: string
  }
  setRollForm: (update: (prev: RollsTabForm) => RollsTabForm) => void
  strategy: ReturnType<typeof useOptionsStrategy>
}) {
  const optionLegs = legs
    .map((leg, index) => ({ leg, index }))
    .filter((item) => item.leg.kind !== 'stock')
  const roll = strategy.data?.roll

  if (!optionLegs.length) {
    return (
      <Card>
        <EmptyState
          title="Нет опционных ног"
          hint="Сначала соберите позицию в конструкторе: роллировать можно только опцион."
        />
      </Card>
    )
  }

  return (
    <div className="space-y-4">
      <Card title="Ролл ноги" subtitle="Закрыть текущий контракт и открыть новый с другими параметрами.">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
          <label className="block text-2xs text-muted">
            <span className="mb-1 block uppercase tracking-wide">Нога</span>
            <select
              value={rollLegIndex}
              onChange={(event) => setRollLegIndex(Number(event.target.value))}
              className={INPUT}
            >
              <option value={-1}>Выберите ногу</option>
              {optionLegs.map(({ leg, index }) => (
                <option key={index} value={index}>
                  #{index + 1} {optionLabel(leg.kind)} {num(leg.strike, 2)} · {fmtDate(leg.expiry)}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-2xs text-muted">
            <span className="mb-1 block uppercase tracking-wide">Новая экспирация</span>
            <input
              type="date"
              value={rollForm.expiry}
              onChange={(event) => setRollForm((prev) => ({ ...prev, expiry: event.target.value }))}
              className={INPUT}
            />
          </label>
          <NumField
            label="Новый страйк"
            value={rollForm.strike}
            step="0.01"
            onChange={(raw) => setRollForm((prev) => ({ ...prev, strike: raw }))}
          />
          <NumField
            label="Цена новой ноги"
            value={rollForm.price}
            step="0.01"
            onChange={(raw) => setRollForm((prev) => ({ ...prev, price: raw }))}
            hint="за единицу базового актива"
          />
          <NumField
            label="IV новой ноги, %"
            value={rollForm.ivPct}
            step="0.5"
            onChange={(raw) => setRollForm((prev) => ({ ...prev, ivPct: raw }))}
            hint="пусто — останется прежней"
          />
          <NumField
            label="Цена закрытия"
            value={rollForm.closePrice}
            step="0.01"
            onChange={(raw) => setRollForm((prev) => ({ ...prev, closePrice: raw }))}
            hint="пусто — модельная цена"
          />
        </div>
        <p className="mt-3 text-2xs text-muted">
          Если цена закрытия не задана, старая нога закрывается по модели Блэка–Шоулза. Ролл
          сравнивается с исходной позицией по экономическому результату, включая зафиксированный P/L.
        </p>
      </Card>

      <Card title="Сравнение до и после">
        {!rollForm.expiry || !rollForm.strike || rollForm.price === '' ? (
          <EmptyState
            title="Заполните параметры новой ноги"
            hint="Нужны дата экспирации, страйк и цена нового контракта."
          />
        ) : strategy.isLoading ? (
          <Spinner label="Считаем ролл…" />
        ) : strategy.error ? (
          <ErrorBox error={strategy.error} />
        ) : roll ? (
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <StatTile
                label="Денежный поток ролла"
                value={rub(roll.net_credit, 0)}
                hint="кредит — деньги приходят, дебет — уходят"
              />
              <StatTile
                label="Зафиксировано по старой ноге"
                value={rub(roll.realized_pnl, 0)}
                hint={`цена закрытия ${rub(roll.close_price, 2)}`}
              />
              <StatTile
                label="Макс. прибыль после"
                value={moneyOrUnbounded(
                  roll.after_metrics.max_profit,
                  roll.after_metrics.unbounded_profit,
                )}
                delta={
                  roll.change.max_profit_delta !== null
                    ? rub(roll.change.max_profit_delta, 0)
                    : undefined
                }
                hint="изменение к позиции до ролла"
              />
              <StatTile
                label="Макс. убыток после"
                value={moneyOrUnbounded(
                  roll.after_metrics.max_loss,
                  roll.after_metrics.unbounded_loss,
                )}
                delta={
                  roll.change.max_loss_delta !== null
                    ? rub(roll.change.max_loss_delta, 0)
                    : undefined
                }
                hint="изменение к позиции до ролла"
              />
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              <div className="rounded-card border border-line px-4 py-3">
                <div className="text-2xs uppercase tracking-wide text-muted">Было</div>
                <div className="mt-1 text-xs text-ink-2">
                  {optionLabel(roll.old.kind)} {num(roll.old.strike, 2)} ·{' '}
                  {fmtDate(roll.old.expiry)} · {sideLabel(roll.old.side)}
                </div>
                <div className="text-2xs text-muted">
                  Безубытки:{' '}
                  {roll.change.breakevens_before.length
                    ? roll.change.breakevens_before.map((v) => rub(v, 2)).join(' · ')
                    : '—'}
                </div>
              </div>
              <div className="rounded-card border border-line px-4 py-3">
                <div className="text-2xs uppercase tracking-wide text-muted">Стало</div>
                <div className="mt-1 text-xs text-ink-2">
                  {optionLabel(roll.new.kind)} {num(roll.new.strike, 2)} ·{' '}
                  {fmtDate(roll.new.expiry)} · {sideLabel(roll.new.side)}
                </div>
                <div className="text-2xs text-muted">
                  Безубытки:{' '}
                  {roll.change.breakevens_after.length
                    ? roll.change.breakevens_after.map((v) => rub(v, 2)).join(' · ')
                    : '—'}
                </div>
              </div>
            </div>

            <div>
              <OptionPayoffChart curve={roll.before} compare={roll.after} />
              <p className="mt-2 text-2xs text-muted">
                Пунктир — позиция после ролла на новую экспирацию. Сплошные линии — исходная позиция.
              </p>
            </div>
            <Notes items={roll.notes} />
          </div>
        ) : (
          <EmptyState title="Расчёт ролла недоступен" />
        )}
      </Card>
    </div>
  )
}

interface RollsTabForm {
  expiry: string
  strike: string
  price: string
  ivPct: string
  closePrice: string
}

// ------------------------------------------------------------------ портфель

function PortfolioTab() {
  const { data, isLoading, error } = useOptionsPortfolio(
    { minDays: 7, maxDays: 60, limit: 10 },
    true,
  )

  if (isLoading) return <Spinner label="Подбираем covered call и cash-secured put…" />
  if (error) return <ErrorBox error={error} />
  if (!data) return null
  if (!data.available) {
    return (
      <Card>
        <EmptyState
          title="Подсказок нет"
          hint={data.reason ?? 'В выбранных портфелях нет акций и свободных денег.'}
        />
        <Notes items={data.notes} />
      </Card>
    )
  }

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile label="Свободные деньги" value={rub(data.cash, 0)} hint="для обеспечения put-опционов" />
        <StatTile label="Акций в портфеле" value={num(data.positions.length, 0)} hint="под covered call" />
        <StatTile
          label="Найдено идей"
          value={num(data.covered_calls.length + data.cash_secured_puts.length, 0)}
          hint="по доходности премии"
        />
      </div>

      <Card
        title="Covered call"
        subtitle="Короткий call против акций, которые уже есть в портфеле. Доходность — премия к споту."
        bodyClassName={data.covered_calls.length ? 'p-0' : 'p-4'}
      >
        {data.covered_calls.length === 0 ? (
          <EmptyState
            title="Нет подходящих covered call"
            hint="Нужны акции с опционами и достаточным открытым интересом в выбранном диапазоне дней."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1020px] text-xs">
              <thead>
                <tr className="border-b border-line text-left text-2xs uppercase text-muted">
                  <th className="px-3 py-2 font-medium">Бумага</th>
                  <th className="px-3 py-2 text-right font-medium">Акций</th>
                  <th className="px-3 py-2 text-right font-medium">Страйк</th>
                  <th className="px-3 py-2 text-right font-medium">Экспирация</th>
                  <th className="px-3 py-2 text-right font-medium">Контрактов</th>
                  <th className="px-3 py-2 text-right font-medium">Премия/контракт</th>
                  <th className="px-3 py-2 text-right font-medium">Всего премии</th>
                  <th className="px-3 py-2 text-right font-medium">Доходность</th>
                  <th className="px-3 py-2 text-right font-medium">Годовая</th>
                  <th className="px-3 py-2 text-right font-medium">IV</th>
                </tr>
              </thead>
              <tbody>
                {data.covered_calls.map((row) => (
                  <tr key={row.secid} className="border-b border-line/60">
                    <td className="px-3 py-2">
                      <div className="font-medium text-ink">{row.name}</div>
                      <div className="text-2xs text-muted">
                        {row.underlying} · спот {rub(row.spot, 2)} · OI {num(row.open_interest, 0)}
                      </div>
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{num(row.quantity, 0)}</td>
                    <td className="tnum px-3 py-2 text-right text-ink">{num(row.strike, 2)}</td>
                    <td className="px-3 py-2 text-right text-ink-2">
                      {fmtDate(row.expiry)}
                      <div className="text-2xs text-muted">{daysWord(row.days)}</div>
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{num(row.contracts, 0)}</td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{rub(row.premium_rub, 0)}</td>
                    <td className="tnum px-3 py-2 text-right font-medium text-ink">
                      {rub(row.total_premium, 0)}
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{pct(row.yield_pct)}</td>
                    <td className="tnum px-3 py-2 text-right font-semibold text-[var(--good-text)]">
                      {pct(row.annualized_pct)}
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{pct(row.iv)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card
        title="Cash-secured put"
        subtitle="Короткий put, полностью обеспеченный свободными деньгами. Контрактов — сколько влезает по деньгам."
        bodyClassName={data.cash_secured_puts.length ? 'p-0' : 'p-4'}
      >
        {data.cash_secured_puts.length === 0 ? (
          <EmptyState
            title="Нет подходящих cash-secured put"
            hint="Либо не хватает свободных денег на обеспечение, либо нет ликвидных OTM put."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[980px] text-xs">
              <thead>
                <tr className="border-b border-line text-left text-2xs uppercase text-muted">
                  <th className="px-3 py-2 font-medium">Бумага</th>
                  <th className="px-3 py-2 text-right font-medium">Страйк</th>
                  <th className="px-3 py-2 text-right font-medium">Экспирация</th>
                  <th className="px-3 py-2 text-right font-medium">Контрактов</th>
                  <th className="px-3 py-2 text-right font-medium">Обеспечение</th>
                  <th className="px-3 py-2 text-right font-medium">Премия/контракт</th>
                  <th className="px-3 py-2 text-right font-medium">Всего премии</th>
                  <th className="px-3 py-2 text-right font-medium">Доходность</th>
                  <th className="px-3 py-2 text-right font-medium">Годовая</th>
                  <th className="px-3 py-2 text-right font-medium">IV</th>
                </tr>
              </thead>
              <tbody>
                {data.cash_secured_puts.map((row) => (
                  <tr key={row.secid} className="border-b border-line/60">
                    <td className="px-3 py-2">
                      <div className="font-medium text-ink">{row.underlying}</div>
                      <div className="text-2xs text-muted">OI {num(row.open_interest, 0)}</div>
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink">{num(row.strike, 2)}</td>
                    <td className="px-3 py-2 text-right text-ink-2">
                      {fmtDate(row.expiry)}
                      <div className="text-2xs text-muted">{daysWord(row.days)}</div>
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{num(row.contracts, 0)}</td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">
                      {rub(row.required_cash, 0)}
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{rub(row.premium_rub, 0)}</td>
                    <td className="tnum px-3 py-2 text-right font-medium text-ink">
                      {rub(row.total_premium, 0)}
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{pct(row.yield_pct)}</td>
                    <td className="tnum px-3 py-2 text-right font-semibold text-[var(--good-text)]">
                      {pct(row.annualized_pct)}
                    </td>
                    <td className="tnum px-3 py-2 text-right text-ink-2">{pct(row.iv)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Позиции портфеля" bodyClassName="p-0">
        <div className="divide-y divide-line/60">
          {data.positions.map((position) => (
            <div key={position.secid} className="flex items-center justify-between gap-3 px-4 py-2">
              <div>
                <div className="text-xs font-medium text-ink">{position.name}</div>
                <div className="text-2xs text-muted">
                  {position.secid} · {num(position.quantity, 0)} шт. · лот {position.lot_size}
                </div>
              </div>
              <Badge tone={position.has_options ? 'info' : 'neutral'}>
                {position.has_options
                  ? `опционы есть${position.spot ? ` · спот ${rub(position.spot, 0)}` : ''}`
                  : 'опционов нет'}
              </Badge>
            </div>
          ))}
        </div>
      </Card>

      <div className="text-2xs text-muted">
        Данные на {fmtDate(data.as_of)}.
        <Notes items={data.notes} />
      </div>
    </div>
  )
}

// --------------------------------------------------------------------- страница

export default function OptionsPage() {
  const [tab, setTab] = useState<Tab>('scanner')
  const [underlying, setUnderlying] = useState('')
  const [expiry, setExpiry] = useState('')
  const [legs, setLegs] = useState<OptionLegInput[]>([])
  const [rollLegIndex, setRollLegIndex] = useState(-1)
  const [rollForm, setRollForm] = useState<RollsTabForm>({
    expiry: '',
    strike: '',
    price: '',
    ivPct: '',
    closePrice: '',
  })

  const assets = useOptionsAssets()
  const assetList = assets.data?.items ?? []
  const asset = assetList.find((item) => item.underlying === underlying)

  // Начальная бумага и серия: первая доступная и ближайшая не менее чем за неделю.
  useEffect(() => {
    if (!underlying && assetList.length) setUnderlying(assetList[0].underlying)
  }, [assetList, underlying])

  useEffect(() => {
    if (!asset) return
    if (!asset.expiries.some((item) => item.date === expiry)) {
      const next = asset.expiries.find((item) => item.days >= 7) ?? asset.expiries[0]
      setExpiry(next?.date ?? '')
    }
  }, [asset, expiry])

  // При выборе другой ноги подставляем её параметры в форму ролла.
  useEffect(() => {
    const leg = legs[rollLegIndex]
    if (!leg || leg.kind === 'stock') return
    setRollForm({
      expiry: leg.expiry ?? '',
      strike: leg.strike ? String(leg.strike) : '',
      price: '',
      ivPct: leg.iv ? String(Number((leg.iv * 100).toFixed(1))) : '',
      closePrice: '',
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rollLegIndex])

  const chain = useOptionsChain(underlying, expiry)
  const spot = chain.data?.spot ?? asset?.spot ?? 0

  const rollLeg = rollLegIndex >= 0 ? legs[rollLegIndex] : undefined
  const newStrike = toNumber(rollForm.strike)
  const newPrice = toNumber(rollForm.price)
  const rollReady = Boolean(
    tab === 'rolls' &&
      rollLeg &&
      rollLeg.kind !== 'stock' &&
      rollForm.expiry &&
      newStrike > 0 &&
      rollForm.price !== '' &&
      newPrice >= 0,
  )

  const strategyBody = useMemo<OptionStrategyInput>(
    () => ({
      underlying,
      spot,
      legs,
      cash: null,
      roll: rollReady
        ? {
            leg_index: rollLegIndex,
            new_expiry: rollForm.expiry,
            new_strike: newStrike,
            new_price: newPrice,
            new_iv: rollForm.ivPct === '' ? null : toNumber(rollForm.ivPct) / 100,
            close_price: rollForm.closePrice === '' ? null : toNumber(rollForm.closePrice),
          }
        : null,
    }),
    [
      underlying,
      spot,
      legs,
      rollReady,
      rollLegIndex,
      rollForm.expiry,
      rollForm.ivPct,
      rollForm.closePrice,
      newStrike,
      newPrice,
    ],
  )

  const strategy = useOptionsStrategy(
    strategyBody,
    (tab === 'builder' || tab === 'rolls') && legs.length > 0 && spot > 0 && Boolean(underlying),
  )

  const openInBuilder = (nextUnderlying: string, nextExpiry: string) => {
    setUnderlying(nextUnderlying)
    setExpiry(nextExpiry)
    setLegs([])
    setRollLegIndex(-1)
    setTab('builder')
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-ink">Опционы Мосбиржи</h1>
          <p className="text-2xs text-muted">
            Опционы на акции · IV по Блэку–Шоулзу из середины спреда · P/L в рублях с учётом лота
          </p>
        </div>
        <SegmentedControl options={TABS} value={tab} onChange={setTab} />
      </div>

      {tab === 'scanner' && <ScannerTab onOpen={openInBuilder} />}
      {tab === 'builder' && (
        <BuilderTab
          underlying={underlying}
          setUnderlying={setUnderlying}
          expiry={expiry}
          setExpiry={setExpiry}
          legs={legs}
          setLegs={setLegs}
          setRollLegIndex={setRollLegIndex}
          strategy={strategy}
        />
      )}
      {tab === 'rolls' && (
        <RollsTab
          legs={legs}
          rollLegIndex={rollLegIndex}
          setRollLegIndex={setRollLegIndex}
          rollForm={rollForm}
          setRollForm={setRollForm}
          strategy={strategy}
        />
      )}
      {tab === 'portfolio' && <PortfolioTab />}
    </div>
  )
}
