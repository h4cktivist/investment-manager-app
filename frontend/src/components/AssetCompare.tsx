import { useCorrelationPair } from '../hooks/useApi'
import type { CorrelationPairResult } from '../lib/api'
import { correlationStrength, fmtDate, num, pct, signedNumber } from '../lib/format'
import { SingleAssetPicker } from './SingleAssetPicker'
import { PairPriceChart } from './charts'
import { Card, ErrorBox, Spinner, StatTile } from './ui'

/**
 * Сравнение выбранной бумаги с любой другой бумагой Мосбиржи.
 *
 * Вторую бумагу ищем тем же поиском, что и в форме сделки: тикер, название
 * или ISIN. Корреляция и ковариация считаются по дневным доходностям на общей
 * сетке торговых дней, поэтому результат совпадает с матрицей корреляций.
 */
export default function AssetCompare({
  baseSecid,
  baseName,
  period,
  value,
  onChange,
}: {
  baseSecid: string
  baseName: string
  period: string
  value: string
  onChange: (value: string) => void
}) {
  const same = Boolean(value && value === baseSecid)
  const query = useCorrelationPair(baseSecid, value, period)

  return (
    <Card
      title="Сравнение с другой бумагой"
      subtitle={`${baseName}: динамика цен, корреляция и ковариация на общей истории`}
    >
      <div className="max-w-md">
        <SingleAssetPicker
          label="Вторая бумага"
          value={value}
          onChange={onChange}
          placeholder="Тикер, название или ISIN"
        />
      </div>

      {same ? (
        <p className="mt-3 text-xs text-[var(--critical)]">
          Выберите другую бумагу — с самой собой сравнивать нечего.
        </p>
      ) : !value ? (
        <p className="mt-3 text-2xs text-muted">
          Найдите вторую бумагу по тикеру, названию или ISIN — подсказки придут с Мосбиржи.
        </p>
      ) : query.isLoading ? (
        <Spinner label="Сравниваю бумаги…" />
      ) : query.error ? (
        <ErrorBox error={query.error} />
      ) : !query.data?.available ? (
        <p className="mt-3 text-xs text-ink-2">
          {query.data?.reason ?? 'Недостаточно данных для сравнения'}
        </p>
      ) : (
        <CompareResult result={query.data} />
      )}
    </Card>
  )
}

function CompareResult({ result }: { result: CorrelationPairResult }) {
  const left = result.left
  const right = result.right
  const correlation = result.correlation ?? 0
  const positive = correlation >= 0
  const leftName = left?.name ?? 'Первая бумага'
  const rightName = right?.name ?? 'Вторая бумага'

  return (
    <div className="mt-4 space-y-3">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-2xs text-muted">
        <span>
          {leftName}
          {left ? ` (${left.secid}) · волатильность ${pct(left.volatility, 1)}` : ''}
        </span>
        <span>
          {rightName}
          {right ? ` (${right.secid}) · волатильность ${pct(right.volatility, 1)}` : ''}
        </span>
      </div>

      <PairPriceChart
        series={result.series ?? []}
        leftName={leftName}
        rightName={rightName}
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label="Корреляция"
          value={
            <span style={{ color: positive ? 'var(--critical)' : 'var(--good-text)' }}>
              {signedNumber(correlation)}
            </span>
          }
          hint={correlationStrength(correlation)}
        />
        <StatTile
          label="Ковариация за день"
          value={`${num(result.covariance_pct2, 3)} %²`}
          hint="по дневным доходностям"
        />
        <StatTile
          label="Ковариация за год"
          value={`${num(result.covariance_annual_pct2, 1)} %²`}
          hint="дневная × 252"
        />
        <StatTile
          label="Общих наблюдений"
          value={num(result.observations, 0)}
          hint={
            result.start && result.end
              ? `${fmtDate(result.start)} — ${fmtDate(result.end)}`
              : undefined
          }
        />
      </div>

      <p className="text-2xs text-muted">
        {result.method ?? 'Дневные доходности чистых цен'}. График нормирован на начало
        общего периода, в подсказке — абсолютные цены. Расчёт не зависит от того, есть ли
        бумаги в портфеле.
      </p>
    </div>
  )
}
