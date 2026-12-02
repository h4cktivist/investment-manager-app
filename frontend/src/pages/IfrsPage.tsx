import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'

import { AssetPicker, type PickedAsset } from '../components/AssetPicker'
import { Badge, Button, Card, EmptyState, ErrorBox, Spinner, cx } from '../components/ui'
import {
  api,
  type AssetSearchResult,
  type IfrsFigure,
  type IfrsIssuer,
  type IfrsPeriodType,
  type IfrsReport,
  type IfrsReportDetail,
} from '../lib/api'
import { fmtDateTime, num, rub } from '../lib/format'

const PERIODS: { value: IfrsPeriodType; label: string }[] = [
  { value: 'YEAR', label: 'Год' },
  { value: 'H1', label: '6 месяцев' },
  { value: '9M', label: '9 месяцев' },
  { value: 'Q1', label: '3 месяца' },
]

const PERIOD_LABELS: Record<string, string> = {
  YEAR: 'год',
  H1: '6 месяцев',
  '9M': '9 месяцев',
  Q1: '3 месяца',
}

const SCALES = [
  { value: 'auto', label: 'Авто' },
  { value: '1', label: 'рубли' },
  { value: '1000', label: 'тыс.' },
  { value: '1000000', label: 'млн' },
  { value: '1000000000', label: 'млрд' },
]

const CURRENCIES = ['RUB', 'USD', 'EUR', 'KZT', 'CNY']

const SECTION_LABELS: Record<string, string> = {
  assets: 'Активы',
  liabilities: 'Обязательства',
  equity: 'Капитал',
  income: 'Прибыль и убытки',
  cash_flow: 'Денежные потоки',
}

const SECTION_ORDER = ['assets', 'liabilities', 'equity', 'income', 'cash_flow']

const KEY_METRICS: { metric: string; label: string }[] = [
  { metric: 'total_assets', label: 'Активы' },
  { metric: 'revenue', label: 'Выручка' },
  { metric: 'net_profit', label: 'Чистая прибыль' },
  { metric: 'total_debt', label: 'Совокупный долг' },
  { metric: 'net_debt', label: 'Чистый долг' },
]

function money(value: number, currency: string): string {
  if (!Number.isFinite(value)) return '—'
  if (currency === 'RUB') return rub(value, 0)
  return `${num(value, 0)} ${currency}`
}

function scaleLabel(scale: number): string {
  if (scale >= 1_000_000_000) return 'млрд'
  if (scale >= 1_000_000) return 'млн'
  if (scale >= 1_000) return 'тыс.'
  return 'рубли'
}

function periodLabel(report: IfrsReport): string {
  const period = PERIOD_LABELS[report.period_type] ?? report.period_type
  return `${report.fiscal_year} · ${period}`
}

export default function IfrsPage() {
  const queryClient = useQueryClient()
  const fileRef = useRef<HTMLInputElement>(null)

  const [issuerId, setIssuerId] = useState<number | ''>('')
  const [showIssuerForm, setShowIssuerForm] = useState(false)
  const [newIssuer, setNewIssuer] = useState('')
  const [newInn, setNewInn] = useState('')
  const [newSecids, setNewSecids] = useState<PickedAsset[]>([])

  const [file, setFile] = useState<File | null>(null)
  const [fiscalYear, setFiscalYear] = useState(new Date().getFullYear() - 1)
  const [periodType, setPeriodType] = useState<IfrsPeriodType>('YEAR')
  const [currency, setCurrency] = useState('RUB')
  const [scale, setScale] = useState('auto')
  const [note, setNote] = useState('')

  const [selectedReportId, setSelectedReportId] = useState<number | null>(null)

  const issuers = useQuery({
    queryKey: ['ifrs-issuers'],
    queryFn: () => api.get<IfrsIssuer[]>('/ifrs/issuers'),
  })
  const reports = useQuery({
    queryKey: ['ifrs-reports'],
    queryFn: () => api.get<IfrsReport[]>('/ifrs/reports'),
  })
  const detail = useQuery({
    queryKey: ['ifrs-report', selectedReportId],
    queryFn: () => api.get<IfrsReportDetail>(`/ifrs/reports/${selectedReportId}`),
    enabled: selectedReportId !== null,
  })

  const issuerOptions = issuers.data ?? []
  const activeIssuerId: number | '' =
    issuerId !== ''
      ? issuerId
      : issuerOptions.length > 0
        ? issuerOptions[0].id
        : ''
  const activeIssuer = issuerOptions.find((item) => item.id === activeIssuerId) ?? null

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['ifrs-issuers'] })
    queryClient.invalidateQueries({ queryKey: ['ifrs-reports'] })
    queryClient.invalidateQueries({ queryKey: ['ifrs-report'] })
  }

  const createIssuer = useMutation({
    mutationFn: () =>
      api.post<IfrsIssuer>('/ifrs/issuers', {
        name: newIssuer.trim(),
        inn: newInn.trim() || null,
        secids: newSecids.map((item) => item.secid),
      }),
    onSuccess: (created) => {
      setIssuerId(created.id)
      setNewIssuer('')
      setNewInn('')
      setNewSecids([])
      setShowIssuerForm(false)
      queryClient.invalidateQueries({ queryKey: ['ifrs-issuers'] })
    },
  })

  const linkAsset = useMutation({
    mutationFn: (payload: { issuerId: number; secid: string }) =>
      api.post<IfrsIssuer>(`/ifrs/issuers/${payload.issuerId}/assets`, { secid: payload.secid }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['ifrs-issuers'] }),
  })

  const unlinkAsset = useMutation({
    mutationFn: (payload: { issuerId: number; assetId: number }) =>
      api.del<IfrsIssuer>(`/ifrs/issuers/${payload.issuerId}/assets/${payload.assetId}`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['ifrs-issuers'] }),
  })

  const pickNewAsset = (item: AssetSearchResult) => {
    setNewSecids((prev) =>
      prev.some((asset) => asset.secid === item.secid)
        ? prev
        : [
            ...prev,
            {
              secid: item.secid,
              name: item.short_name ?? item.name ?? item.secid,
            },
          ],
    )
    // Эмитент и ИНН подставляются из карточки бумаги, но ручной ввод важнее.
    setNewIssuer((prev) => prev.trim() || item.issuer?.slice(0, 256) || '')
    setNewInn((prev) => prev.trim() || item.issuer_inn?.slice(0, 16) || '')
  }

  const upload = useMutation({
    mutationFn: async () => {
      if (!file) throw new Error('Выберите файл отчёта')
      if (activeIssuerId === '') throw new Error('Сначала добавьте эмитента')
      const form = new FormData()
      form.append('file', file)
      form.append('issuer_id', String(activeIssuerId))
      form.append('fiscal_year', String(fiscalYear))
      form.append('period_type', periodType)
      form.append('currency', currency)
      if (scale !== 'auto') form.append('scale', scale)
      if (note.trim()) form.append('note', note.trim())
      return api.postForm<IfrsReportDetail>('/ifrs/reports', form)
    },
    onSuccess: (created) => {
      setSelectedReportId(created.id)
      setFile(null)
      setNote('')
      if (fileRef.current) fileRef.current.value = ''
      invalidate()
    },
  })

  const remove = useMutation({
    mutationFn: (id: number) => api.del<void>(`/ifrs/reports/${id}`),
    onSuccess: (_data, id) => {
      if (selectedReportId === id) setSelectedReportId(null)
      invalidate()
    },
  })

  const saveFigure = useMutation({
    mutationFn: (payload: { reportId: number; figureId: number; value: number }) =>
      api.patch<IfrsFigure>(
        `/ifrs/reports/${payload.reportId}/figures/${payload.figureId}`,
        { value: payload.value },
      ),
    onSuccess: () => invalidate(),
  })

  const uploadError = upload.error instanceof Error ? upload.error.message : null
  const canUpload = Boolean(file) && activeIssuerId !== '' && !upload.isPending

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold text-ink">Отчётность МСФО</h1>
        <p className="text-2xs text-muted">
          Загрузите отчёт эмитента в PDF, XLSX или CSV — показатели активов, обязательств,
          капитала, прибыли и денежных потоков распознаются автоматически.
        </p>
      </div>

      <div className="grid gap-4 xl:grid-cols-[380px_minmax(0,1fr)]">
        <div className="space-y-4">
          <Card title="Эмитент" subtitle="Отчётность хранится по компании-эмитенту">
            {issuers.isLoading ? (
              <Spinner label="Загружаю эмитентов…" />
            ) : issuers.error ? (
              <ErrorBox error={issuers.error} />
            ) : issuerOptions.length === 0 ? (
              <EmptyState
                title="Эмитентов пока нет"
                hint="Добавьте компанию, чтобы загрузить её отчёт по МСФО."
              />
            ) : (
              <>
                <label className="block">
                  <span className="mb-1 block text-2xs uppercase tracking-wide text-muted">
                    Компания
                  </span>
                  <select
                    value={activeIssuerId}
                    onChange={(event) => setIssuerId(Number(event.target.value))}
                    className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
                  >
                    {issuerOptions.map((issuer) => (
                      <option key={issuer.id} value={issuer.id}>
                        {issuer.name}
                        {issuer.inn ? ` · ИНН ${issuer.inn}` : ''}
                      </option>
                    ))}
                  </select>
                </label>

                {activeIssuer && (
                  <div className="mt-3 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-2xs uppercase tracking-wide text-muted">
                        Бумаги эмитента
                      </span>
                      <span className="text-2xs text-muted">{activeIssuer.assets.length}</span>
                    </div>
                    {activeIssuer.assets.length === 0 && (
                      <p className="text-2xs text-muted">
                        Пока не привязаны — найдите тикер акции или облигации ниже.
                      </p>
                    )}
                    <AssetPicker
                      selected={activeIssuer.assets.map((asset) => ({
                        secid: asset.secid,
                        name: asset.name,
                      }))}
                      onPick={(item) =>
                        linkAsset.mutate({ issuerId: activeIssuer.id, secid: item.secid })
                      }
                      onRemove={(secid) => {
                        const asset = activeIssuer.assets.find((item) => item.secid === secid)
                        if (asset) {
                          unlinkAsset.mutate({ issuerId: activeIssuer.id, assetId: asset.id })
                        }
                      }}
                      placeholder="Привязать акцию или облигацию"
                    />
                    {linkAsset.isPending && <p className="text-2xs text-muted">Привязываю…</p>}
                    {linkAsset.error instanceof Error && (
                      <p className="text-2xs text-[var(--critical)]">{linkAsset.error.message}</p>
                    )}
                    {unlinkAsset.error instanceof Error && (
                      <p className="text-2xs text-[var(--critical)]">{unlinkAsset.error.message}</p>
                    )}
                  </div>
                )}
              </>
            )}

            <div className="mt-3">
              {!showIssuerForm ? (
                <Button onClick={() => setShowIssuerForm(true)}>+ Добавить эмитента</Button>
              ) : (
                <form
                  className="space-y-2"
                  onSubmit={(event) => {
                    event.preventDefault()
                    if (newIssuer.trim()) createIssuer.mutate()
                  }}
                >
                  <input
                    value={newIssuer}
                    onChange={(event) => setNewIssuer(event.target.value)}
                    placeholder="Название компании"
                    className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
                  />
                  <input
                    value={newInn}
                    onChange={(event) => setNewInn(event.target.value)}
                    placeholder="ИНН (необязательно)"
                    className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
                  />
                  <AssetPicker
                    selected={newSecids}
                    onPick={pickNewAsset}
                    onRemove={(secid) =>
                      setNewSecids((prev) => prev.filter((item) => item.secid !== secid))
                    }
                    placeholder="Найти акцию или облигацию эмитента"
                  />
                  <p className="text-2xs text-muted">
                    Начните вводить тикер — название компании и ИНН подставятся из карточки
                    бумаги. Привязать можно несколько акций и облигаций.
                  </p>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="primary"
                      type="submit"
                      disabled={!newIssuer.trim() || createIssuer.isPending}
                    >
                      {createIssuer.isPending ? 'Создаю…' : 'Создать'}
                    </Button>
                    <Button
                      onClick={() => {
                        setShowIssuerForm(false)
                        setNewIssuer('')
                        setNewInn('')
                        setNewSecids([])
                      }}
                    >
                      Отмена
                    </Button>
                  </div>
                  {createIssuer.error instanceof Error && (
                    <p className="text-2xs text-[var(--critical)]">{createIssuer.error.message}</p>
                  )}
                </form>
              )}
            </div>
          </Card>

          <Card
            title="Загрузить отчёт"
            subtitle="PDF с текстовым слоем, XLSX или CSV. Скан без текста не подойдёт"
          >
            <div className="space-y-3">
              <label className="block">
                <span className="mb-1 block text-2xs uppercase tracking-wide text-muted">Файл</span>
                <input
                  ref={fileRef}
                  type="file"
                  accept=".pdf,.xlsx,.xlsm,.csv,application/pdf,text/csv"
                  onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                  className="block w-full text-xs text-ink-2 file:mr-3 file:rounded-md file:border file:border-line file:bg-surface file:px-3 file:py-1.5 file:text-xs file:text-ink hover:file:bg-raised"
                />
              </label>

              <div className="grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="mb-1 block text-2xs uppercase tracking-wide text-muted">Год</span>
                  <input
                    type="number"
                    min={2000}
                    max={2100}
                    value={fiscalYear}
                    onChange={(event) => setFiscalYear(Number(event.target.value))}
                    className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-2xs uppercase tracking-wide text-muted">
                    Период
                  </span>
                  <select
                    value={periodType}
                    onChange={(event) => setPeriodType(event.target.value as IfrsPeriodType)}
                    className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
                  >
                    {PERIODS.map((period) => (
                      <option key={period.value} value={period.value}>
                        {period.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="mb-1 block text-2xs uppercase tracking-wide text-muted">
                    Валюта
                  </span>
                  <select
                    value={currency}
                    onChange={(event) => setCurrency(event.target.value)}
                    className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
                  >
                    {CURRENCIES.map((code) => (
                      <option key={code} value={code}>
                        {code}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-2xs uppercase tracking-wide text-muted">
                    Единицы
                  </span>
                  <select
                    value={scale}
                    onChange={(event) => setScale(event.target.value)}
                    className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
                  >
                    {SCALES.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <input
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder="Комментарий (необязательно)"
                className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
              />

              <Button
                variant="primary"
                onClick={() => upload.mutate()}
                disabled={!canUpload}
                className="w-full justify-center"
              >
                {upload.isPending ? 'Разбираю отчёт…' : 'Загрузить и разобрать'}
              </Button>
              {uploadError && (
                <p className="rounded-md border border-[var(--critical)]/40 px-2.5 py-2 text-2xs text-[var(--critical)]">
                  {uploadError}
                </p>
              )}
              <p className="text-2xs text-muted">
                «Авто» определяет единицы по заголовку: «в тыс. руб.», «в млн руб.» и т. п.
              </p>
            </div>
          </Card>
        </div>

        <div className="space-y-4">
          <Card
            title="Отчёты"
            subtitle={
              reports.data?.length
                ? `${reports.data.length} загружено · нажмите на строку, чтобы посмотреть показатели`
                : 'Пока ни одного отчёта'
            }
            bodyClassName="p-0"
          >
            {reports.isLoading ? (
              <Spinner />
            ) : reports.error ? (
              <div className="p-4">
                <ErrorBox error={reports.error} />
              </div>
            ) : !reports.data?.length ? (
              <EmptyState
                title="Отчётов нет"
                hint="Добавьте эмитента и загрузите первый отчёт по МСФО."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[720px] text-xs">
                  <thead>
                    <tr className="border-b border-line text-left text-2xs uppercase text-muted">
                      <th className="px-3 py-2 font-medium">Эмитент</th>
                      <th className="px-3 py-2 font-medium">Период</th>
                      <th className="px-3 py-2 font-medium">Файл</th>
                      <th className="px-3 py-2 text-right font-medium">Показатели</th>
                      <th className="px-3 py-2 font-medium">Статус</th>
                      <th className="px-3 py-2 font-medium">Загружен</th>
                      <th className="px-3 py-2" />
                    </tr>
                  </thead>
                  <tbody>
                    {reports.data.map((report) => (
                      <tr
                        key={report.id}
                        onClick={() => setSelectedReportId(report.id)}
                        className={cx(
                          'cursor-pointer border-b border-line/60 hover:bg-raised',
                          selectedReportId === report.id && 'bg-raised',
                        )}
                      >
                        <td className="px-3 py-2 font-medium text-ink">{report.issuer_name}</td>
                        <td className="px-3 py-2 text-ink-2">{periodLabel(report)}</td>
                        <td className="px-3 py-2">
                          <div className="max-w-[180px] truncate text-ink-2" title={report.filename}>
                            {report.filename}
                          </div>
                          <div className="text-2xs uppercase text-muted">
                            {report.file_format} · {scaleLabel(report.scale)} · {report.currency}
                          </div>
                        </td>
                        <td className="tnum px-3 py-2 text-right text-ink-2">
                          {report.figures_count}
                        </td>
                        <td className="px-3 py-2">
                          <span title={report.warnings.join('\n')}>
                            {report.status === 'PARSED' ? (
                              <Badge tone="good">распознан</Badge>
                            ) : (
                              <Badge tone="warn">
                                частично{report.warnings.length ? ` · ${report.warnings.length}` : ''}
                              </Badge>
                            )}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-2xs text-muted">
                          {fmtDateTime(report.created_at)}
                        </td>
                        <td className="px-3 py-2 text-right">
                          <button
                            type="button"
                            title="Удалить отчёт"
                            onClick={(event) => {
                              event.stopPropagation()
                              if (window.confirm(`Удалить отчёт «${report.filename}»?`)) {
                                remove.mutate(report.id)
                              }
                            }}
                            className="rounded px-1.5 py-0.5 text-2xs text-muted hover:bg-surface hover:text-[var(--critical)]"
                          >
                            ✕
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {selectedReportId !== null && (
            <Card
              title={detail.data ? `${detail.data.issuer_name} · ${periodLabel(detail.data)}` : 'Показатели'}
              subtitle={
                detail.data
                  ? `${detail.data.figures.length} показателей · ${scaleLabel(detail.data.scale)} · ${detail.data.currency}`
                  : undefined
              }
              actions={
                detail.data && (
                  <div className="flex items-center gap-2">
                    <a
                      href={`/api/ifrs/reports/${detail.data.id}/file`}
                      className="text-2xs text-ink-2 underline underline-offset-2 hover:text-ink"
                    >
                      Скачать файл
                    </a>
                    <Button
                      variant="danger"
                      onClick={() => {
                        if (window.confirm('Удалить этот отчёт?')) remove.mutate(detail.data.id)
                      }}
                    >
                      Удалить
                    </Button>
                  </div>
                )
              }
            >
              {detail.isLoading ? (
                <Spinner />
              ) : detail.error ? (
                <ErrorBox error={detail.error} />
              ) : detail.data ? (
                <ReportBody
                  report={detail.data}
                  onSave={(figureId, value) =>
                    saveFigure.mutate({
                      reportId: detail.data.id,
                      figureId,
                      value,
                    })
                  }
                />
              ) : null}
            </Card>
          )}
        </div>
      </div>
    </div>
  )
}

function ReportBody({
  report,
  onSave,
}: {
  report: IfrsReportDetail
  onSave: (figureId: number, value: number) => void
}) {
  const bySection = new Map<string, IfrsFigure[]>()
  for (const figure of report.figures) {
    const list = bySection.get(figure.section) ?? []
    list.push(figure)
    bySection.set(figure.section, list)
  }
  const keyFigures = KEY_METRICS.map((item) => ({
    ...item,
    figure: report.figures.find((figure) => figure.metric === item.metric),
  })).filter((item) => item.figure)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-2xs text-muted">
        <span>Файл: {report.filename}</span>
        <span>Формат: {report.file_format.toUpperCase()}</span>
        <span>
          Единицы отчёта: {scaleLabel(report.scale)} (значения умножены на{' '}
          {num(report.scale, 0)})
        </span>
        <span>Загружен: {fmtDateTime(report.created_at)}</span>
      </div>

      {report.note && <p className="text-xs text-ink-2">{report.note}</p>}

      {report.warnings.length > 0 && (
        <div className="rounded-md border border-[var(--warning)]/40 px-3 py-2">
          <p className="text-2xs font-medium text-ink">Замечания парсера</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-2xs text-ink-2">
            {report.warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
        </div>
      )}

      {keyFigures.length > 0 && (
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
          {keyFigures.map((item) => (
            <div key={item.metric} className="rounded-md border border-line px-3 py-2">
              <div className="text-2xs uppercase tracking-wide text-muted">{item.label}</div>
              <div className="tnum mt-0.5 text-sm font-semibold text-ink">
                {money(item.figure!.value, report.currency)}
              </div>
            </div>
          ))}
        </div>
      )}

      {SECTION_ORDER.filter((section) => bySection.has(section)).map((section) => (
        <div key={section}>
          <h3 className="mb-1 text-2xs uppercase tracking-wide text-muted">
            {SECTION_LABELS[section] ?? section}
          </h3>
          <table className="w-full text-xs">
            <tbody>
              {bySection.get(section)!.map((figure) => (
                <tr key={figure.metric} className="border-b border-line/50 last:border-0">
                  <td className="py-1.5 pr-3 align-top">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-ink">{figure.title}</span>
                      {figure.is_derived && <Badge tone="info">расчёт</Badge>}
                    </div>
                    <div className="text-2xs text-muted">
                      <span className="font-mono">{figure.metric}</span>
                      {figure.raw_label && (
                        <span title={figure.raw_label}> · «{figure.raw_label}»</span>
                      )}
                    </div>
                  </td>
                  <td className="py-1.5 text-right align-top">
                    <EditableValue
                      figure={figure}
                      currency={report.currency}
                      onSave={(value) => figure.id !== null && onSave(figure.id, value)}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  )
}

function EditableValue({
  figure,
  currency,
  onSave,
}: {
  figure: IfrsFigure
  currency: string
  onSave: (value: number) => void
}) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState('')
  const cancelled = useRef(false)

  const start = () => {
    if (figure.id === null) return
    cancelled.current = false
    setText(String(Math.round(figure.value * 100) / 100))
    setEditing(true)
  }

  const commit = () => {
    if (cancelled.current) {
      cancelled.current = false
      return
    }
    const parsed = Number(text.replace(/\s/g, '').replace(',', '.'))
    if (Number.isFinite(parsed) && parsed !== figure.value) onSave(parsed)
    setEditing(false)
  }

  if (editing) {
    return (
      <input
        autoFocus
        value={text}
        onChange={(event) => setText(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.currentTarget.blur()
          } else if (event.key === 'Escape') {
            cancelled.current = true
            setEditing(false)
          }
        }}
        className="tnum w-36 rounded border border-line bg-surface px-1.5 py-0.5 text-right text-xs text-ink"
      />
    )
  }

  return (
    <button
      type="button"
      onClick={start}
      disabled={figure.id === null}
      title={
        figure.id === null
          ? 'Расчётный показатель — изменить нельзя'
          : 'Нажмите, чтобы исправить значение'
      }
      className={cx(
        'tnum rounded px-1 text-xs font-medium text-ink',
        figure.id !== null && 'hover:bg-raised',
      )}
    >
      {money(figure.value, currency)}
    </button>
  )
}
