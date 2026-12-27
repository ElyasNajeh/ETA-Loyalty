import { useQuery } from '@tanstack/react-query'
import { ChevronDown } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AsyncContent } from '@/components/shared/async-content'
import type { PageResult } from '@/components/shared/data-table'
import { SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import type { ApiError } from '@/lib/api/errors'
import {
  branchName,
  branchOperational,
  useBranchSubscription,
  useOwnerApi,
  useOwnerBranch,
  type BranchSubscription,
} from './api'

export function BranchChoices({
  value,
  onChange,
  operational = false,
  allowAll = false,
}: {
  value: string
  onChange: (branch: string) => void
  operational?: boolean
  allowAll?: boolean
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const [criteria, setCriteria] = useState({ search: '', page: 1 })
  const query = useQuery<PageResult<BranchSubscription>, ApiError>({
    queryKey: [...api.key, 'branches', 'picker', api.language, criteria],
    queryFn: ({ signal }) =>
      api.request('/my/subscription/branches', {
        params: {
          ...criteria,
          search: criteria.search || undefined,
          page_size: 10,
          sort_by: 'branch_name',
          sort_language: api.language,
          sort_direction: 'asc',
        },
        signal,
      }),
  })
  return (
    <div className="grid min-w-0 gap-2">
      <SearchInput
        label={t('workspace.branchSearch')}
        value={criteria.search}
        onChange={(search) => setCriteria({ search, page: 1 })}
      />
      {allowAll && (
        <Button
          variant={value ? 'ghost' : 'outline'}
          className="justify-start"
          onClick={() => onChange('')}
        >
          {t('workspace.allBranches')}
        </Button>
      )}
      {query.isPending && <AsyncContent state="loading" />}
      {query.error && (
        <AsyncContent
          state="error"
          title={t('feedback.errorTitle')}
          description={t('feedback.errorDescription')}
          error={query.error}
          retry={() => void query.refetch()}
        />
      )}
      {query.data?.items.length === 0 && (
        <p className="text-sm text-muted-foreground">{t('feedback.noMatches')}</p>
      )}
      {query.data?.items.map((branch) => (
        <Button
          key={branch.branch_id}
          variant={branch.branch_id === value ? 'outline' : 'ghost'}
          className="h-auto min-h-11 justify-start whitespace-normal text-start"
          disabled={operational && !branchOperational(branch)}
          onClick={() => onChange(branch.branch_id)}
        >
          <bdi>{branchName(branch, api.language)}</bdi>
          {!branchOperational(branch) && (
            <span className="text-xs">
              {t(`owner.status.${branch.is_active ? branch.status : 'DISABLED'}`, {
                defaultValue: t('workspace.unavailableBranch'),
              })}
            </span>
          )}
        </Button>
      ))}
      {query.data && (criteria.page > 1 || query.data.total_pages > 1) && (
        <div className="flex flex-wrap justify-between gap-1">
          <Button
            variant="outline"
            disabled={criteria.page <= 1}
            onClick={() => setCriteria({ ...criteria, page: criteria.page - 1 })}
          >
            {t('owner.previous')}
          </Button>
          <Button
            variant="outline"
            disabled={criteria.page >= query.data.total_pages}
            onClick={() => setCriteria({ ...criteria, page: criteria.page + 1 })}
          >
            {t('owner.next')}
          </Button>
        </div>
      )}
    </div>
  )
}

export default function OwnerBranchSelector() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const selected = useBranchSubscription(branch.branchId)
  const details = useRef<HTMLDetailsElement>(null)
  const [open, setOpen] = useState(false)
  const label = selected.data
    ? branchName(selected.data, api.language)
    : branch.invalid || selected.error || selected.data === null
      ? t('workspace.unavailableBranch')
      : branch.selected
        ? t('workspace.chooseBranch')
        : t('workspace.allBranches')
  return (
    <details
      ref={details}
      className="workspace-owner-branch relative"
      onToggle={(event) => setOpen(event.currentTarget.open)}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && details.current?.open) {
          details.current.open = false
          details.current.querySelector('summary')?.focus()
        }
      }}
    >
      <summary
        className="flex min-h-11 max-w-60 cursor-pointer list-none items-center justify-between gap-2 rounded-md border border-border px-3 text-sm font-semibold focus-visible:outline-2"
        aria-label={`${t('workspace.branchSelector')}: ${label}`}
      >
        <bdi className="truncate">{label}</bdi>
        <ChevronDown aria-hidden="true" className="size-4 shrink-0" />
      </summary>
      {open && (
        <div className="absolute start-0 top-full z-30 mt-1 grid max-h-[min(26rem,60dvh)] w-[min(19rem,calc(100vw-1.5rem))] overflow-auto rounded-lg border border-border bg-surface p-2 shadow-lg">
          <BranchChoices
            value={branch.selected}
            allowAll
            onChange={(id) => {
              branch.select(id)
              if (details.current) {
                details.current.open = false
                details.current.querySelector('summary')?.focus()
              }
            }}
          />
        </div>
      )}
    </details>
  )
}
