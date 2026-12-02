import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { api, qs, type AssetSearchResult } from '../lib/api'
import { CLASS_LABELS } from '../lib/format'

export interface PickedAsset {
  secid: string
  name: string
}

/**
 * Поиск бумаг на Мосбирже и список выбранных тикеров.
 *
 * Работает так же, как выбор актива в форме сделки: начните вводить тикер
 * или название, затем выберите инструмент из подсказок. Эмитент при этом
 * получает привязку к конкретной акции или облигации.
 */
export function AssetPicker({
  selected,
  onPick,
  onRemove,
  placeholder = 'Тикер или название бумаги',
}: {
  selected: PickedAsset[]
  onPick: (item: AssetSearchResult) => void
  onRemove: (secid: string) => void
  placeholder?: string
}) {
  const [term, setTerm] = useState('')
  const taken = new Set(selected.map((item) => item.secid))

  const { data = [], isFetching } = useQuery({
    queryKey: ['asset-search', term],
    queryFn: () => api.get<AssetSearchResult[]>(`/assets/search${qs({ q: term, limit: 8 })}`),
    enabled: term.trim().length >= 2,
    staleTime: 300_000,
  })

  const found = data.filter(
    (item) =>
      !taken.has(item.secid) &&
      (item.asset_class === 'SHARE' || item.asset_class === 'BOND'),
  )

  return (
    <div className="space-y-2">
      {selected.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {selected.map((item) => (
            <li
              key={item.secid}
              className="flex items-center gap-1 rounded-full border border-line bg-raised py-0.5 pl-2 pr-1 text-2xs"
            >
              <span className="font-mono text-ink">{item.secid}</span>
              <span className="max-w-[140px] truncate text-muted" title={item.name}>
                {item.name}
              </span>
              <button
                type="button"
                title="Отвязать"
                onClick={() => onRemove(item.secid)}
                className="rounded-full px-1 text-muted hover:bg-surface hover:text-[var(--critical)]"
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="relative">
        <input
          value={term}
          onChange={(event) => setTerm(event.target.value)}
          placeholder={placeholder}
          className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink"
        />
        {term.trim().length >= 2 && (
          <ul className="absolute z-20 mt-1 max-h-56 w-full overflow-y-auto rounded-md border border-line bg-surface shadow-lg">
            {found.length === 0 ? (
              <li className="px-2.5 py-2 text-2xs text-muted">
                {isFetching ? 'Ищу на Мосбирже…' : 'Ничего не найдено'}
              </li>
            ) : (
              found.map((item) => (
                <li key={item.secid}>
                  <button
                    type="button"
                    onClick={() => {
                      onPick(item)
                      setTerm('')
                    }}
                    className="flex w-full items-start justify-between gap-2 px-2.5 py-1.5 text-left text-2xs hover:bg-raised"
                  >
                    <span className="min-w-0">
                      <span className="block truncate text-ink">
                        {item.short_name ?? item.name ?? item.secid}
                      </span>
                      <span className="block truncate text-muted">
                        {CLASS_LABELS[item.asset_class] ?? item.asset_class}
                        {item.issuer ? ` · ${item.issuer}` : ''}
                      </span>
                    </span>
                    <span className="shrink-0 font-mono text-muted">{item.secid}</span>
                  </button>
                </li>
              ))
            )}
          </ul>
        )}
      </div>
    </div>
  )
}
