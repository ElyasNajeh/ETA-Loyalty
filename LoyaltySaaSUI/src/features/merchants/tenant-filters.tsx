import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { usePreferences } from '@/features/preferences/context'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { ApiError } from '@/lib/api/errors'
import { branchApi, merchantApi, useMerchantsApi, type Branch, type Merchant } from './api'
import { translatedField } from './data-format'

type Entry = Pick<Branch, 'id' | 'name' | 'name_ar' | 'name_en'>
interface Page {
  items: Entry[]
  total_pages: number
}

export function TenantFilters({
  merchant,
  branch,
  onMerchant,
  onBranch,
}: {
  merchant?: string
  branch?: string
  onMerchant?: (value: string) => void
  onBranch: (value: string) => void
}) {
  return (
    <>
      {onMerchant && <EntityPicker selected={merchant} update={onMerchant} />}
      {merchant && (
        <EntityPicker key={merchant} merchant={merchant} selected={branch} update={onBranch} />
      )}
    </>
  )
}

function EntityPicker({
  merchant,
  selected,
  update,
}: {
  merchant?: string
  selected?: string
  update: (value: string) => void
}) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useMerchantsApi()
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const path = merchant ? branchApi(merchant) : '/merchants'
  const params = {
    search: search || undefined,
    page,
    page_size: 20,
    sort_by: 'name',
    sort_language: language,
  }
  const query = useQuery<Page, ApiError>({
    queryKey: [...api.lists, 'picker', path, params],
    enabled: open,
    queryFn: ({ signal }) => api.request(path, { params, signal }),
  })
  const current = useQuery<Entry, ApiError>({
    queryKey: merchant ? api.branch(merchant, selected ?? '') : api.detail(selected ?? ''),
    enabled: Boolean(selected),
    queryFn: ({ signal }) =>
      api.request<Branch | Merchant>(
        merchant ? branchApi(merchant, selected) : merchantApi(selected ?? ''),
        { signal },
      ),
  })
  const label = (entry: Entry) =>
    translatedField(entry.name, entry.name_ar, entry.name_en, language) ?? entry.name
  const kind = merchant ? 'billing.chooseBranch' : 'billing.chooseMerchant'
  return (
    <details
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
      className="max-w-sm min-w-0"
    >
      <summary className="cursor-pointer rounded-lg border border-border-strong p-2.5 text-sm font-semibold">
        {current.data ? <bdi>{label(current.data)}</bdi> : t(kind)}
      </summary>
      {open && (
        <div className="grid gap-2 p-2">
          <SearchInput
            label={t(merchant ? 'billing.searchBranch' : 'billing.searchMerchant')}
            value={search}
            onChange={(value) => {
              setSearch(value)
              setPage(1)
            }}
          />
          {selected && (
            <Button
              variant="ghost"
              onClick={() => {
                update('')
                setOpen(false)
              }}
            >
              {t('billing.clearSelection')}
            </Button>
          )}
          <QuerySection query={query}>
            {(result) => (
              <>
                {!result.items.length && <p>{t('billing.noRecords')}</p>}
                <ul className="max-h-48 overflow-y-auto">
                  {result.items.map((entry) => (
                    <li key={entry.id}>
                      <Button
                        variant="ghost"
                        aria-pressed={selected === entry.id}
                        onClick={() => {
                          update(entry.id)
                          setOpen(false)
                        }}
                      >
                        <bdi>{label(entry)}</bdi>
                      </Button>
                    </li>
                  ))}
                </ul>
                {result.total_pages > 1 && (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      disabled={page <= 1}
                      onClick={() => setPage(page - 1)}
                    >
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
                )}
              </>
            )}
          </QuerySection>
        </div>
      )}
    </details>
  )
}
