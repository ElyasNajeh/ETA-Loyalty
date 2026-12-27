import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SearchInput } from '@/components/shared/list-controls'
import type { PageResult } from '@/components/shared/data-table'
import { Button } from '@/components/ui/button'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { ApiError } from '@/lib/api/errors'

export function EntityPicker<Row extends { id: string }>({
  title,
  scope,
  load,
  display,
  selected,
  pick,
  minimumSearchLength = 0,
}: {
  title: string
  scope: readonly unknown[]
  load: (
    criteria: { search?: string; page: number; page_size: number },
    signal: AbortSignal,
  ) => Promise<PageResult<Row>>
  display: (row: Row) => string
  selected: readonly string[]
  pick: (row: Row) => void
  minimumSearchLength?: number
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const params = { search: search.trim() || undefined, page, page_size: 20 }
  const ready = search.trim().length >= minimumSearchLength
  const query = useQuery<PageResult<Row>, ApiError>({
    queryKey: [...scope, params],
    enabled: ready,
    queryFn: ({ signal }) => load(params, signal),
    placeholderData: keepPreviousData,
  })
  return (
    <div className="grid min-w-0 gap-2">
      <SearchInput
        label={title}
        value={search}
        onChange={(value) => {
          setSearch(value)
          setPage(1)
        }}
      />
      {ready && (
        <QuerySection query={query}>
          {(data) => (
            <>
              {data.items.length ? (
                <ul className="grid gap-1">
                  {data.items.map((row) => (
                    <li key={row.id}>
                      <Button
                        className="w-full justify-start whitespace-normal text-start"
                        variant={selected.includes(row.id) ? 'outline' : 'ghost'}
                        aria-pressed={selected.includes(row.id)}
                        disabled={query.isPlaceholderData}
                        onClick={() => pick(row)}
                      >
                        <bdi>{display(row)}</bdi>
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>{t('feedback.noMatches')}</p>
              )}
              {(page > 1 || data.total_pages > 1) && (
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                    {t('owner.previous')}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={page >= data.total_pages || query.isPlaceholderData}
                    onClick={() => setPage(page + 1)}
                  >
                    {t('owner.next')}
                  </Button>
                </div>
              )}
            </>
          )}
        </QuerySection>
      )}
    </div>
  )
}
