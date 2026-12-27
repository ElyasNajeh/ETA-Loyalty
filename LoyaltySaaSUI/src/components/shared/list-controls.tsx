import { Search, X } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { searchDelay } from '@/lib/api/list-state'

export function SearchInput({
  value,
  label,
  onChange,
  limit = 255,
}: {
  value: string
  label: string
  onChange: (value: string) => void
  limit?: number
}) {
  const [draft, setDraft] = useState(value)
  const [committed, setCommitted] = useState(value)
  const timer = useRef<number | undefined>(undefined)
  const latestChange = useRef(onChange)
  useEffect(() => {
    latestChange.current = onChange
  }, [onChange])
  useEffect(() => {
    window.clearTimeout(timer.current)
    return () => window.clearTimeout(timer.current)
  }, [value])
  if (committed !== value) {
    setCommitted(value)
    setDraft(value)
  }
  return (
    <label className="grid min-w-0 flex-1 gap-1 text-sm font-semibold">
      {label}
      <span className="relative block">
        <Search
          className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
          aria-hidden="true"
        />
        <input
          className="auth-input min-h-11 ps-9 font-normal"
          type="search"
          value={draft}
          maxLength={limit}
          onChange={(event) => {
            const next = event.currentTarget.value
            setDraft(next)
            window.clearTimeout(timer.current)
            timer.current = window.setTimeout(() => {
              if (next.trim() !== value) latestChange.current(next.trim())
            }, searchDelay)
          }}
        />
      </span>
    </label>
  )
}

export function FilterBar({ children }: { children: ReactNode }) {
  return <div className="mb-4 flex flex-wrap items-end gap-3 [&>label]:min-w-30">{children}</div>
}

export function ListSelect({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: string
  options: [string, string][]
  onChange: (value: string) => void
}) {
  return (
    <label className="grid max-w-full gap-1 text-sm font-semibold">
      {label}
      <select
        className="min-h-11 min-w-0 rounded-lg border border-border-strong bg-surface px-2 font-normal"
        value={value}
        onChange={(event) => onChange(event.currentTarget.value)}
      >
        {options.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
    </label>
  )
}

export function ActiveFilters({
  filters,
  reset,
  canReset,
}: {
  filters: { id: string; label: string; clear: () => void }[]
  reset: () => void
  canReset: boolean
}) {
  const { t } = useTranslation()
  if (!filters.length && !canReset) return null
  return (
    <div className="mb-3 flex flex-wrap gap-2" aria-label={t('manage.activeFilters')} role="group">
      {filters.map(({ id, label, clear }) => (
        <Button
          key={id}
          variant="outline"
          className="max-w-full px-2 text-xs"
          onClick={clear}
          aria-label={t('manage.clearFilter', { filter: label })}
        >
          <span className="truncate">
            <bdi>{label}</bdi>
          </span>
          <X className="size-4 shrink-0" aria-hidden="true" />
        </Button>
      ))}
      <Button variant="ghost" className="text-xs" onClick={reset}>
        {t('manage.resetFilters')}
      </Button>
    </div>
  )
}
