import { useMemo } from 'react'

import type { BondItem } from '../lib/api'
import { daysWord, fmtDate, rub } from '../lib/format'
import { Card, cx } from './ui'

const DAY = 86_400_000
const MONTHS = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек']

function dateMs(value: string): number {
  const [year, month, day] = value.slice(0, 10).split('-').map(Number)
  return Date.UTC(year, (month ?? 1) - 1, day ?? 1)
}

function todayMs(): number {
  const now = new Date()
  return Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())
}

function position(ts: number, start: number, span: number): number {
  return ((ts - start) / span) * 100
}

interface Tick {
  ts: number
  label: string
  major: boolean
}

/** Деления оси: помесячно на коротком горизонте, по годам на длинном. */
function buildTicks(start: number, end: number): Tick[] {
  const startDate = new Date(start)
  const endDate = new Date(end)
  const months =
    (endDate.getUTCFullYear() - startDate.getUTCFullYear()) * 12 +
    (endDate.getUTCMonth() - startDate.getUTCMonth())

  if (months <= 18) {
    const ticks: Tick[] = []
    let cursor = Date.UTC(startDate.getUTCFullYear(), startDate.getUTCMonth() + 1, 1)
    while (cursor <= end) {
      const date = new Date(cursor)
      const january = date.getUTCMonth() === 0
      ticks.push({
        ts: cursor,
        label: january ? String(date.getUTCFullYear()) : MONTHS[date.getUTCMonth()],
        major: january,
      })
      cursor = Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 1)
    }
    return ticks
  }

  const ticks: Tick[] = []
  let year = startDate.getUTCFullYear()
  if (startDate.getUTCMonth() > 0) year += 1
  for (; ; year += 1) {
    const ts = Date.UTC(year, 0, 1)
    if (ts > end) break
    ticks.push({ ts, label: String(year), major: true })
  }
  return ticks
}

/**
 * Диаграмма Ганта по срокам погашения облигаций.
 *
 * Полоса начинается сегодня и заканчивается датой погашения, ромб отмечает
 * оферту. Если оферта уже прошла, она остаётся только подписью в строке.
 */
export function BondTimeline({ items }: { items: BondItem[] }) {
  const model = useMemo(() => {
    const today = todayMs()
    const dated = items
      .filter((item): item is BondItem & { maturity_date: string } => Boolean(item.maturity_date))
      .map((bond) => ({
        bond,
        maturity: dateMs(bond.maturity_date),
        offer: bond.offer_date ? dateMs(bond.offer_date) : null,
      }))
      .sort((a, b) => a.maturity - b.maturity)

    if (dated.length === 0) return null

    const lastMaturity = Math.max(...dated.map((row) => row.maturity))
    const futureOffers = dated
      .map((row) => row.offer)
      .filter((offer): offer is number => offer !== null && offer >= today)
    const lastOffer = futureOffers.length > 0 ? Math.max(...futureOffers) : today
    const end = Math.max(lastMaturity, lastOffer, today + 30 * DAY) + 30 * DAY
    const start = today
    return {
      today,
      start,
      span: end - start,
      dated,
      ticks: buildTicks(start, end),
    }
  }, [items])

  if (!model) {
    return (
      <Card title="Сроки погашения и оферты">
        <p className="py-6 text-center text-xs text-muted">
          У облигаций не указаны даты погашения — построить шкалу не из чего.
        </p>
      </Card>
    )
  }

  const { today, start, span, dated, ticks } = model
  const overdue = dated.filter((row) => row.maturity < today).length
  const withoutDates = items.length - dated.length

  return (
    <Card
      title="Сроки погашения и оферты"
      subtitle="Полоса идёт от сегодняшнего дня до погашения, ромб — дата оферты"
    >
      <div className="overflow-x-auto">
        <div className="min-w-[760px]">
          <div className="mb-1 flex items-end">
            <div className="w-[220px] shrink-0" />
            <div className="relative h-5 flex-1 border-b border-line">
              {ticks.map((tick) => (
                <span
                  key={tick.ts}
                  className={cx(
                    'absolute -translate-x-1/2 whitespace-nowrap text-2xs',
                    tick.major ? 'font-medium text-ink-2' : 'text-muted',
                  )}
                  style={{ left: `${position(tick.ts, start, span)}%` }}
                >
                  {tick.label}
                </span>
              ))}
            </div>
          </div>

          <div className="space-y-1">
            {dated.map(({ bond, maturity, offer }) => {
              const passed = maturity < today
              const soon = !passed && maturity - today <= 365 * DAY
              const width = Math.max(0.4, position(maturity, start, span))
              const offerPct =
                offer !== null && offer >= today ? position(offer, start, span) : null
              return (
                <div key={bond.asset_id} className="group flex items-center">
                  <div className="w-[220px] shrink-0 pr-3">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="truncate text-xs font-medium text-ink" title={bond.name}>
                        {bond.name}
                      </span>
                      <span
                        className={cx(
                          'shrink-0 text-2xs',
                          passed ? 'text-bad' : 'text-muted',
                        )}
                      >
                        {fmtDate(bond.maturity_date)}
                      </span>
                    </div>
                    <div
                      className={cx('truncate text-2xs', passed ? 'text-bad' : 'text-muted')}
                    >
                      {bond.secid}
                      {passed
                        ? ' · срок прошёл'
                        : bond.days_to_maturity !== null
                          ? ` · ${daysWord(bond.days_to_maturity)}`
                          : ''}
                      {bond.offer_date ? ` · оферта ${fmtDate(bond.offer_date)}` : ''}
                    </div>
                  </div>

                  <div
                    className="relative h-9 flex-1 rounded-md group-hover:bg-raised"
                    title={[
                      `${bond.name} (${bond.secid})`,
                      `Погашение: ${fmtDate(bond.maturity_date)}`,
                      bond.offer_date ? `Оферта: ${fmtDate(bond.offer_date)}` : null,
                      `Стоимость: ${rub(bond.market_value, 0)}`,
                    ]
                      .filter(Boolean)
                      .join('\n')}
                  >
                    {ticks.map((tick) => (
                      <span
                        key={tick.ts}
                        className="absolute inset-y-0 w-px bg-grid"
                        style={{ left: `${position(tick.ts, start, span)}%` }}
                      />
                    ))}

                    <div
                      className={cx(
                        'absolute top-1/2 h-2.5 -translate-y-1/2 rounded-full',
                        passed ? 'bg-bad' : soon ? 'bg-warn' : 'bg-accent',
                      )}
                      style={{ left: 0, width: `${width}%` }}
                    />

                    {offerPct !== null && (
                      <>
                        <span
                          className="absolute inset-y-1.5 w-px -translate-x-1/2 bg-[var(--series-2)]"
                          style={{ left: `${offerPct}%` }}
                        />
                        <span
                          className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rotate-45 border-2 border-surface bg-[var(--series-2)]"
                          style={{ left: `${offerPct}%` }}
                        />
                      </>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-2xs text-muted">
        <span className="flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-6 rounded-full bg-accent" />
          до погашения
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-6 rounded-full bg-warn" />
          меньше года
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-2.5 rotate-45 bg-[var(--series-2)]" />
          оферта
        </span>
        {overdue > 0 && (
          <span className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-6 rounded-full bg-bad" />
            срок прошёл
          </span>
        )}
        {withoutDates > 0 && <span>Без даты погашения: {withoutDates}</span>}
      </div>
    </Card>
  )
}
