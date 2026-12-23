import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ListSelect, SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { translatedField } from '@/features/merchants/data-format'
import { usePreferences } from '@/features/preferences/context'
import type { ApiError } from '@/lib/api/errors'
import { formatInteger } from '@/lib/format'
import { merchantBillingApi, useBillingApi, type CoverageBranch, type PageResult } from './api'
import { QuerySection } from './list-ui'

export type SelectedBranches = Record<string, string>

export function BranchCoverage({
  merchant,
  period,
  selected,
  onSelect,
  upgrade = false,
}: {
  merchant: string
  period?: string
  selected?: SelectedBranches
  onSelect?: (branches: SelectedBranches) => void
  upgrade?: boolean
}) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useBillingApi()
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(20)
  const [coverage, setCoverage] = useState('')
  const params = {
    page,
    page_size: size,
    search: search || undefined,
    sort_language: language,
    period_id: period,
    covered: coverage === '' ? undefined : coverage === 'true',
  }
  const query = useQuery<PageResult<CoverageBranch>, ApiError>({
    queryKey: [...api.merchant(merchant), 'branches', params],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) =>
      api.request(`${merchantBillingApi(merchant)}/branches`, { signal, params }),
  })
  return (
    <fieldset className="grid min-w-0 gap-3 rounded-lg border border-border p-3">
      <legend className="px-1 font-semibold">
        {t(onSelect ? 'billing.selectBranches' : 'billing.branchCoverage')}
      </legend>
      <div className="flex flex-wrap items-end gap-2">
        <SearchInput
          label={t('billing.searchBranch')}
          value={search}
          onChange={(value) => {
            setSearch(value)
            setPage(1)
          }}
        />
        {period && (
          <ListSelect
            label={t('billing.coverage')}
            value={coverage}
            options={[
              ['', t('billing.all')],
              ['true', t('billing.covered')],
              ['false', t('billing.uncovered')],
            ]}
            onChange={(value) => {
              setCoverage(value)
              setPage(1)
            }}
          />
        )}
      </div>
      {selected && Object.keys(selected).length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {Object.entries(selected).map(([id, name]) => (
            <Button
              key={id}
              variant="outline"
              className="max-w-full"
              aria-label={t('billing.removeBranch', { name })}
              onClick={() => {
                const next = { ...selected }
                delete next[id]
                onSelect?.(next)
              }}
            >
              <bdi className="truncate">{name}</bdi>
              <span aria-hidden="true">×</span>
            </Button>
          ))}
        </div>
      )}
      <QuerySection query={query}>
        {(result) => (
          <>
            {!result.items.length && (
              <p className="text-sm text-muted-foreground">
                {t(search || coverage ? 'billing.noMatchingBranches' : 'billing.noBranches')}
              </p>
            )}
            <ul aria-busy={query.isPlaceholderData || undefined} className="grid gap-1">
              {result.items.map((branch) => {
                const name =
                  translatedField(branch.name, branch.name_ar, branch.name_en, language) ??
                  branch.name
                const label = (
                  <>
                    <bdi className="min-w-0 wrap-anywhere font-semibold">{name}</bdi>
                    <span className="text-xs text-muted-foreground">
                      {t(branch.is_active ? 'billing.enabled' : 'billing.disabled')} ·{' '}
                      {t(branch.covered ? 'billing.covered' : 'billing.uncovered')}
                    </span>
                  </>
                )
                return (
                  <li key={branch.id} className="border-b border-border last:border-0">
                    {onSelect && selected ? (
                      <label className="flex min-h-11 flex-wrap items-center gap-2 py-1.5 text-sm">
                        <input
                          type={upgrade ? 'radio' : 'checkbox'}
                          checked={branch.id in selected}
                          name={upgrade ? `upgrade-${period}` : undefined}
                          disabled={query.isPlaceholderData || (upgrade && branch.covered)}
                          className="size-4 shrink-0 accent-primary"
                          onChange={(event) => {
                            const next = upgrade ? {} : { ...selected }
                            if (event.currentTarget.checked) next[branch.id] = name
                            else delete next[branch.id]
                            onSelect(next)
                          }}
                        />
                        {label}
                      </label>
                    ) : (
                      <div className="flex min-h-10 flex-wrap items-center gap-2 py-1.5 text-sm">
                        {label}
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
            <div className="flex flex-wrap items-end gap-2">
              <ListSelect
                label={t('billing.pageSize')}
                value={String(size)}
                options={[10, 20, 50, 100].map((value) => [
                  String(value),
                  formatInteger(value, language),
                ])}
                onChange={(value) => {
                  setSize(Number(value))
                  setPage(1)
                }}
              />
              <Button variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                {t('billing.previous')}
              </Button>
              <Button
                variant="outline"
                disabled={page >= result.total_pages}
                onClick={() => setPage(page + 1)}
              >
                {t('billing.next')}
              </Button>
            </div>
          </>
        )}
      </QuerySection>
    </fieldset>
  )
}
