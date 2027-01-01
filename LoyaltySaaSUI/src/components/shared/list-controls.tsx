import { Search, SlidersHorizontal, X } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { searchDelay } from '@/lib/api/list-state'
import { WorkspaceDialog } from './workspace-dialog'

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
          className="auth-input search-input min-h-11 font-normal"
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

export type AdvancedFilter = {
  name: string
  label: string
  value: string
  options?: [string, string][]
  limit?: number
}

export function AdvancedFilters({
  fields,
  apply,
}: {
  fields: AdvancedFilter[]
  apply: (filters: Record<string, string>) => void
}) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState<Record<string, string>>()
  const count = fields.filter(({ value }) => value).length
  return (
    <>
      <Button
        variant="outline"
        onClick={() => setDraft(Object.fromEntries(fields.map(({ name, value }) => [name, value])))}
      >
        <SlidersHorizontal className="size-4" aria-hidden="true" />
        {t('feedback.advancedFilters')}
        {count > 0 && <bdi>({count})</bdi>}
      </Button>
      {draft && (
        <WorkspaceDialog title={t('feedback.advancedFilters')} close={() => setDraft(undefined)}>
          <form
            className="grid gap-4"
            onSubmit={(event) => {
              event.preventDefault()
              apply(
                Object.fromEntries(fields.map(({ name }) => [name, (draft[name] ?? '').trim()])),
              )
              setDraft(undefined)
            }}
          >
            {fields.map(({ name, label, options, limit }) => {
              const value = draft[name] ?? ''
              return options ? (
                <ListSelect
                  key={name}
                  label={label}
                  value={value}
                  options={options}
                  onChange={(next) => setDraft({ ...draft, [name]: next })}
                />
              ) : (
                <label key={name} className="grid gap-1 text-sm font-semibold">
                  {label}
                  <input
                    className="auth-input font-normal"
                    value={value}
                    maxLength={limit ?? 255}
                    onChange={(event) => setDraft({ ...draft, [name]: event.currentTarget.value })}
                  />
                </label>
              )
            })}
            <div className="flex flex-wrap justify-end gap-2">
              <Button variant="outline" onClick={() => setDraft(undefined)}>
                {t('actions.cancel')}
              </Button>
              <Button type="submit">{t('feedback.applyFilters')}</Button>
            </div>
          </form>
        </WorkspaceDialog>
      )}
    </>
  )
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
