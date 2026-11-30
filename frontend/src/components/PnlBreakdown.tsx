import { useState } from 'react'

import { pct, rub } from '../lib/format'
import { Money } from './ui'

function signedRub(value: number): string {
  if (Math.abs(value) < 0.005) return rub(0, 0)
  return `${value > 0 ? '+' : '−'}${rub(Math.abs(value), 0)}`
}

function PnlLine({
  label,
  value,
  hint,
}: {
  label: string
  value: number
  hint?: string
}) {
  return (
    <div className="py-0.5">
      <div className="flex items-baseline justify-between gap-3 text-xs">
        <span className="text-ink-2">{label}</span>
        <Money value={value} render={(v) => rub(v, 0)} />
      </div>
      {hint && <div className="text-2xs leading-snug text-muted">{hint}</div>}
    </div>
  )
}

/** Процент прибыли с разбором P/L по наведению. */
export function PnlPercent({
  secid,
  percent,
  priceChange,
  income,
  fees,
  nkdNet,
  nkdCurrent,
  nkdTraded,
  incomeHint = 'дивиденды, купоны и амортизация',
}: {
  secid: string
  percent: number
  priceChange: number
  income: number
  fees: number
  nkdNet: number
  nkdCurrent: number
  nkdTraded: number
  incomeHint?: string
}) {
  const [anchor, setAnchor] = useState<DOMRect | null>(null)
  const percentLabel = `${percent > 0 ? '+' : ''}${pct(percent)}`

  const width = 248
  const left = anchor
    ? Math.min(
        Math.max(anchor.left + anchor.width / 2, width / 2 + 8),
        window.innerWidth - width / 2 - 8,
      )
    : 0
  const above = anchor ? anchor.bottom + 190 > window.innerHeight : false

  const show = (element: HTMLElement) => setAnchor(element.getBoundingClientRect())
  const hide = () => setAnchor(null)

  return (
    <span
      tabIndex={0}
      className="ml-1 cursor-help border-b border-dotted border-muted/60 text-2xs text-muted focus:outline-none"
      onMouseEnter={(event) => show(event.currentTarget)}
      onMouseLeave={hide}
      onFocus={(event) => show(event.currentTarget)}
      onBlur={hide}
      aria-label={`Доходность ${percentLabel}`}
    >
      ({percentLabel})
      {anchor && (
        <div
          role="tooltip"
          className="pointer-events-none fixed z-50 rounded-md border border-line bg-surface px-3 py-2 text-left shadow-lg"
          style={{
            top: above ? anchor.top - 8 : anchor.bottom + 8,
            left,
            width,
            transform: `translate(-50%, ${above ? '-100%' : '0'})`,
          }}
        >
          <div className="mb-1 flex items-baseline justify-between gap-3">
            <span className="text-2xs font-medium text-muted">{secid} · разбор P/L</span>
            <span className="text-2xs text-muted">{percentLabel}</span>
          </div>
          <PnlLine label="Изменение цены" value={priceChange} />
          <PnlLine label="Выплаты" value={income} hint={incomeHint} />
          <PnlLine label="Комиссии" value={-fees} />
          <PnlLine
            label="НКД"
            value={nkdNet}
            hint={`сейчас ${rub(nkdCurrent, 0)} · в сделках ${signedRub(nkdTraded)}`}
          />
        </div>
      )}
    </span>
  )
}
