import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { ListSelect, SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { validEntityId } from '@/features/auth/contracts'
import { BranchEditor } from '@/features/merchants/edit-pages'
import { BillingTable, QuerySection } from '@/features/subscriptions/list-ui'
import { queryPage, statuses, choice } from '@/features/subscriptions/list-state'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import { businessText, formatDate, formatInteger } from '@/lib/format'
import {
  branchName,
  hasCoverage,
  useBranchSubscription,
  useOwnerApi,
  useOwnerBranch,
  type BranchSubscription,
  type Schema,
} from './api'
import { OperationActions } from './operation-actions'
import { CoverageStatus, InvalidBranch } from './presentation'

const sorts = ['branch_name', 'coverage_ends_at'] as const
type BranchRow = BranchSubscription & { id: string }

export function OwnerBranchTable({ subscription = false }: { subscription?: boolean }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const state = useListControls(sorts, 'branch_name', 'asc')
  const status = choice(state.params, 'status', statuses)
  const params = {
    ...queryPage(state),
    branch_id: branch.branchId,
    sort_language: api.language,
    is_active: state.active,
    status,
  }
  const query = useQuery<PageResult<BranchRow>, ApiError>({
    queryKey: [...api.key, 'branches', 'list', params],
    enabled: !branch.invalid,
    queryFn: async ({ signal }) => {
      const page = await api.request<PageResult<BranchSubscription>>('/my/subscription/branches', {
        signal,
        params,
      })
      return { ...page, items: page.items.map((row) => ({ ...row, id: row.branch_id })) }
    },
  })
  const showDate = (value: string | null | undefined) =>
    value ? formatDate(value, api.language) : '—'
  const columns: DataColumn<BranchRow>[] = [
    {
      accessorKey: 'branch_name',
      header: t('owner.branch'),
      cell: ({ row }) => <bdi>{branchName(row.original, api.language)}</bdi>,
    },
    ...(!subscription
      ? ([
          {
            accessorKey: 'address',
            header: t('owner.address'),
            cell: ({ row }) => (
              <bdi>
                {businessText(
                  {
                    ar: row.original.address_ar,
                    en: row.original.address_en,
                    legacy: row.original.address,
                  },
                  api.language,
                )?.text ?? row.original.address}
              </bdi>
            ),
          },
          {
            accessorKey: 'phone',
            header: t('manage.phone'),
            cell: ({ row }) => <bdi dir="ltr">{row.original.phone ?? '—'}</bdi>,
          },
        ] satisfies DataColumn<BranchRow>[])
      : []),
    {
      accessorKey: 'status',
      header: t('owner.coverage'),
      cell: ({ row }) => <CoverageStatus branch={row.original} />,
    },
    ...(subscription
      ? ([
          {
            accessorKey: 'subscription_type',
            header: t('owner.plan'),
            cell: ({ row }) =>
              row.original.subscription_type
                ? t(`billing.plan.${row.original.subscription_type}`)
                : '—',
          },
          {
            accessorKey: 'starts_at',
            header: t('owner.termStart'),
            cell: ({ row }) => showDate(row.original.starts_at),
          },
        ] satisfies DataColumn<BranchRow>[])
      : []),
    {
      accessorKey: 'expires_at',
      header: t('owner.termEnd'),
      cell: ({ row }) => showDate(row.original.expires_at),
    },
    ...(subscription
      ? ([
          {
            accessorKey: 'coverage_ends_at',
            header: t('owner.continuousEnd'),
            cell: ({ row }) => showDate(row.original.coverage_ends_at),
          },
          {
            accessorKey: 'remaining_days',
            header: t('owner.remaining'),
            cell: ({ row }) =>
              row.original.remaining_days == null
                ? '—'
                : formatInteger(row.original.remaining_days, api.language),
          },
        ] satisfies DataColumn<BranchRow>[])
      : ([
          {
            id: 'view',
            header: t('owner.actions'),
            cell: ({ row }) => (
              <Button asChild variant="outline">
                <Link to={branch.link(`/merchant/branches/${row.original.id}`)}>
                  {t(hasCoverage(row.original.status) ? 'manage.editBranch' : 'owner.viewBranch')}
                </Link>
              </Button>
            ),
          },
        ] satisfies DataColumn<BranchRow>[])),
  ]
  if (branch.invalid) return <InvalidBranch />
  return (
    <section className="workspace-panel grid gap-4">
      <div className="flex flex-wrap items-end gap-3">
        <SearchInput
          label={t('workspace.branchSearch')}
          value={state.search}
          onChange={(value) => state.setCriterion('search', value, true)}
        />
        <ListSelect
          label={t('owner.coverage')}
          value={status ?? ''}
          options={[
            ['', t('owner.allStatuses')],
            ...statuses.map((value): [string, string] => [value, t(`owner.status.${value}`)]),
          ]}
          onChange={(value) => state.setCriterion('status', value)}
        />
        <ListSelect
          label={t('manage.sortBy')}
          value={state.sort}
          options={[
            [sorts[0], t('owner.branch')],
            [sorts[1], t('owner.continuousEnd')],
          ]}
          onChange={(value) => state.setCriterion('sort_by', value)}
        />
      </div>
      <BillingTable
        query={query}
        columns={columns}
        state={state}
        label={t('workspace.ownerBranches')}
        filtered={state.filtered || Boolean(status || branch.branchId)}
      />
    </section>
  )
}

export function Component() {
  const { t } = useTranslation()
  return (
    <div className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.ownerBranches')}</h1>
      <OwnerBranchTable />
    </div>
  )
}

export function EditOwnerBranch() {
  const { t } = useTranslation()
  const { branchId } = useParams()
  const api = useOwnerApi()
  const context = useOwnerBranch()
  const subscription = useBranchSubscription(validEntityId(branchId) ? branchId : undefined)
  const cache = useQueryClient()
  const query = useQuery<Schema['BranchResponse'], ApiError>({
    queryKey: [...api.key, 'branches', 'detail', branchId],
    enabled: validEntityId(branchId),
    queryFn: ({ signal }) => api.request(`/my/branches/${branchId}`, { signal }),
  })
  if (!validEntityId(branchId)) return <InvalidBranch />
  return (
    <div className="grid min-w-0 gap-4">
      <Link className="text-link underline" to={context.link('/merchant/branches')}>
        {t('workspace.ownerBranches')}
      </Link>
      <QuerySection query={query}>
        {(data) => (
          <>
            {subscription.data ? (
              <>
                <CoverageStatus branch={subscription.data} />
                <OperationActions
                  key={branchId}
                  actions={['qr']}
                  branchId={branchId}
                  operational={subscription.data.is_active && hasCoverage(subscription.data.status)}
                />
              </>
            ) : (
              subscription.error && (
                <AsyncContent
                  state="error"
                  title={t('feedback.errorTitle')}
                  description={t('feedback.errorDescription')}
                  error={subscription.error}
                  retry={() => void subscription.refetch()}
                />
              )
            )}
            <BranchEditor
              key={data.id}
              branch={data}
              merchantId={api.merchantId}
              owner
              returnTo={
                context.selected
                  ? `/merchant/branches?${new URLSearchParams({ branch: context.selected })}`
                  : '/merchant/branches'
              }
              readOnly={!hasCoverage(subscription.data?.status)}
              onSaved={(saved) => {
                cache.setQueryData([...api.key, 'branches', 'detail', branchId], saved)
                void cache.invalidateQueries({ queryKey: [...api.key, 'branches'] })
                void cache.invalidateQueries({ queryKey: [...api.key, 'dashboard'] })
              }}
            />
          </>
        )}
      </QuerySection>
    </div>
  )
}
