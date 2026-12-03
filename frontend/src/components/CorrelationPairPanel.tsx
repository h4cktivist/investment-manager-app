import { useState } from 'react'

import { useCorrelationPair } from '../hooks/useApi'
import type { CorrelationPairResult } from '../lib/api'
import { correlationStrength, fmtDate, num, pct, signedNumber } from '../lib/format'
import { useSelection } from '../lib/store'
import { SingleAssetPicker } from './SingleAssetPicker'
import { ErrorBox, Spinner } from './ui'

/**
 * Корреляция двух произвольных бумаг: не обязательно из портфеля.
 * Поиск тот же, что в форме сделки — через справочник MOEX ISS.
 */
export default function CorrelationPairPanel() {
  const { period } = useSelection()
  const [left, setLeft] = useState('')
  const [right, setRight] = useState('')

  const same = Boolean(left && right && left === right)
  const query = useCorrelationPair(left, right, period)

  return (
    <div className="space-y-3">
      <div className="grid gap-2 sm:grid-cols-2">
        <SingleAssetPicker label="Первая бумага" value={left} onChange={setLeft} />
        <SingleAssetPicker label="Вторая бумага" value={right} onChange={setRight} />
      </div>

      {same ? (
        <p className="text-xs text-[var(--critical)]">
          Выберите две разные бумаги — корреляция актива с самим собой всегда 1.
        </p>
      ) : !left || !right ? (
        <p className="text-2xs text-muted">
          Начните вводить тикер или название — подсказки придут с Мосбиржи.
        </p>
      ) : query.isLoading ? (
        <Spinner label="Считаю корреляцию…" />
      ) : query.error ? (
        <ErrorBox error={query.error} />
      ) : !query.data?.available ? (
        <p className="text-xs text-ink-2">
          {query.data?.reason ?? 'Недостаточно данных для расчёта'}
        </p>
      ) : (
        <PairResult result={query.data} />
      )}
    </div>
  )
}

function PairResult({ result }: { result: CorrelationPairResult }) {
  const correlation = result.correlation ?? 0
  const positive = correlation >= 0
  const left = result.left
  const right = result.right

  return (
    <div className="space-y-3">
      <div className="rounded-card border border-line bg-raised px-4 py-3">
        <div className="text-2xs uppercase tracking-wide text-muted">Корреляция</div>
        <div className="mt-1 flex flex-wrap items-baseline gap-2">
          <span
            className="tnum text-3xl font-semibold"
            style={{ color: positive ? 'var(--critical)' : 'var(--good-text)' }}
          >
            {signedNumber(correlation)}
          </span>
          <span className="text-xs text-ink-2">{correlationStrength(correlation)}</span>
        </div>
        <div className="mt-1 text-2xs text-muted">
          {fmtDate(result.start)} — {fmtDate(result.end)} · {result.observations ?? 0} общих
          наблюдений
          {result.min_observations ? ` (минимум ${result.min_observations})` : ''}
        </div>
      </div>

      <div className="grid gap-2 sm:grid-cols-2">
        <div className="rounded border border-line px-3 py-2">
          <div className="text-2xs text-muted">Ковариация за день</div>
          <div className="mt-0.5 tnum font-medium text-ink">
            {num(result.covariance_pct2, 3)} %²
          </div>
        </div>
        <div className="rounded border border-line px-3 py-2">
          <div className="text-2xs text-muted">Ковариация за год (×252)</div>
          <div className="mt-0.5 tnum font-medium text-ink">
            {num(result.covariance_annual_pct2, 1)} %²
          </div>
        </div>
      </div>

      {result.cointegration ? (
        <div className="grid gap-2 sm:grid-cols-3">
          <div className="rounded border border-line px-3 py-2">
            <div className="text-2xs text-muted">Коинтеграция</div>
            <div
              className="mt-0.5 font-medium"
              style={{
                color: result.cointegration.is_cointegrated
                  ? 'var(--good-text)'
                  : 'var(--text-muted)',
              }}
            >
              {result.cointegration.is_cointegrated ? 'Есть' : 'Нет'}
              {result.cointegration.is_cointegrated && result.cointegration.confidence
                ? ` · ${result.cointegration.confidence} %`
                : ''}
            </div>
          </div>
          <div className="rounded border border-line px-3 py-2">
            <div className="text-2xs text-muted">ADF-статистика</div>
            <div className="mt-0.5 tnum font-medium text-ink">
              {num(result.cointegration.statistic, 2)}
              <span className="ml-1 text-2xs text-muted">
                порог {num(result.cointegration.critical_5, 2)}
              </span>
            </div>
          </div>
          <div className="rounded border border-line px-3 py-2">
            <div className="text-2xs text-muted">Полураспад спреда</div>
            <div className="mt-0.5 tnum font-medium text-ink">
              {result.cointegration.half_life
                ? `${num(result.cointegration.half_life, 1)} дн.`
                : '—'}
            </div>
          </div>
        </div>
      ) : (
        <p className="text-2xs text-muted">
          Коинтеграция: нужно минимум 60 общих торговых дней — на коротком окне тест
          не даёт надёжного ответа.
        </p>
      )}

      <div className="space-y-2">
        {[left, right].map((asset) =>
          asset ? (
            <div key={asset.secid} className="rounded-card border border-line px-3 py-2">
              <div className="flex items-baseline justify-between gap-2">
                <div className="min-w-0 truncate text-xs font-semibold text-ink">
                  {asset.name}
                </div>
                <div className="shrink-0 text-2xs text-muted">{asset.secid}</div>
              </div>
              <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-2xs text-ink-2">
                <span>{asset.asset_class_label}</span>
                <span>волатильность {pct(asset.volatility, 1)}</span>
                <span>{asset.observations} дн.</span>
              </div>
            </div>
          ) : null,
        )}
      </div>

      <p className="text-2xs text-muted">
        {result.method ?? 'Дневные доходности чистых цен'}. Коинтеграция — тест
        Энгла–Грейнджера по логарифмам цен: ADF по остаткам регрессии. Расчёт не зависит
        от того, есть ли бумаги в портфеле: важна только история цен за выбранный период.
      </p>
    </div>
  )
}
