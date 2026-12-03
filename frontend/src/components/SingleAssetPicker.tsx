import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { api, qs, type AssetSearchResult } from '../lib/api'

const inputClass =
  'w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-muted focus:border-[var(--series-1)] focus:outline-none'

/**
 * Поиск одной бумаги на Мосбирже по тикеру, названию или ISIN.
 *
 * Пока пользователь печатает, запросы идут только за подсказками. Выбранный
 * тикер фиксируется по клику на подсказку, Enter или уходу из поля — так
 * сравнение и корреляция не пересчитываются на каждую букву.
 */
export function SingleAssetPicker({
  label,
  value,
  onChange,
  placeholder = 'SBER или Сбербанк',
}: {
  label: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const [term, setTerm] = useState('')
  const [name, setName] = useState('')
  const [open, setOpen] = useState(false)

  const { data: found = [], isFetching } = useQuery({
    queryKey: ['asset-search', term],
    queryFn: () =>
      api.get<AssetSearchResult[]>(`/assets/search${qs({ q: term, limit: 8 })}`),
    enabled: term.trim().length >= 2,
    staleTime: 300_000,
  })

  const reset = () => {
    setDraft(null)
    setTerm('')
    setOpen(false)
  }

  const choose = (item: AssetSearchResult) => {
    onChange(item.secid)
    setName(item.short_name ?? item.name ?? '')
    reset()
  }

  const commit = (raw: string) => {
    const code = raw.trim().toUpperCase()
    onChange(code)
    if (!code) setName('')
    reset()
  }

  const change = (raw: string) => {
    setDraft(raw.toUpperCase())
    setTerm(raw)
    setName('')
    setOpen(true)
  }

  const inputValue = draft ?? value

  return (
    <label className="relative block">
      <span className="mb-1 block text-2xs uppercase tracking-wide text-muted">{label}</span>
      <input
        value={inputValue}
        onChange={(event) => change(event.target.value)}
        onFocus={() => setOpen(true)}
        onBlur={() =>
          window.setTimeout(() => {
            if (draft === null) {
              setOpen(false)
              return
            }
            // на уходе из поля принимаем только точное совпадение с подсказкой,
            // иначе можно случайно отправить название как тикер
            const code = draft.trim().toUpperCase()
            const match = found.find((item) => item.secid.toUpperCase() === code)
            if (match) choose(match)
            else {
              setName('')
              reset()
            }
          }, 150)
        }
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            commit(inputValue)
          }
          if (event.key === 'Escape') {
            setName('')
            reset()
          }
        }}
        placeholder={placeholder}
        className={inputClass}
        autoComplete="off"
      />
      {name && <span className="mt-0.5 block truncate text-2xs text-muted">{name}</span>}

      {open && term.trim().length >= 2 && (
        <ul className="absolute z-20 mt-1 max-h-52 w-full overflow-y-auto rounded-md border border-line bg-surface shadow-lg">
          {found.map((item) => (
            <li key={item.secid}>
              <button
                type="button"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(item)}
                className="flex w-full items-center justify-between gap-2 px-2 py-1.5 text-left text-2xs hover:bg-raised"
              >
                <span className="min-w-0 truncate text-ink">
                  {item.short_name ?? item.name ?? item.secid}
                </span>
                <span className="shrink-0 text-muted">{item.secid}</span>
              </button>
            </li>
          ))}
          {!found.length && (
            <li className="px-2 py-1.5 text-2xs text-muted">
              {isFetching ? 'Ищу на Мосбирже…' : 'Ничего не найдено'}
            </li>
          )}
        </ul>
      )}
    </label>
  )
}
