import { VoucherValue } from '@/components/shared/voucher-value'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useIdentity } from '@/features/auth/context'
import { staffCan } from './staff-access'
import { AsyncContent } from '@/components/shared/async-content'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { ListSelect, SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { BillingTable, DateFilter } from '@/features/subscriptions/list-ui'
import { queryPage, readDates } from '@/features/subscriptions/list-state'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import { formatDate, formatInteger } from '@/lib/format'
import { branchName, useOwnerApi, useOwnerBranch, type Schema } from './api'
import { CustomerMetrics } from './customer-metrics'
import { ContextActions } from './operation-actions'
import { InvalidBranch } from './presentation'

const RecoveryDialog = lazy(() => import('./recovery-dialog'))
const staffSorts = ['created_at', 'full_name', 'phone'] as const
const sorts = [...staffSorts, 'points_balance'] as const
type Customer = Schema['CustomerListRow']

export function Component() {
  const branch = useOwnerBranch()
  if (branch.invalid) return <InvalidBranch />
  return <Customers key={branch.branchId ?? 'all'} />
}

function Customers() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const availableSorts = api.employee ? staffSorts : sorts
  const state = useListControls(availableSorts, 'created_at')
  const canRecover = staffCan(useIdentity(), 'recover')
  const directory = api.employee ? '/employee/customers' : '/merchant/customers'
  const dates = readDates(state.params)
  const params = {
    ...queryPage(state),
    sort_by: state.sort,
    ...dates,
    is_active: state.active,
    registration_branch_id: branch.branchId,
  }
  const query = useQuery<PageResult<Customer>, ApiError>({
    queryKey: [...api.key, 'customers', 'list', params],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => api.request('/my/customers', { signal, params }),
  })
  const [recovery, setRecovery] = useState<Customer>()
  const columns: DataColumn<Customer>[] = [
    {
      accessorKey: 'full_name',
      header: t('owner.customer'),
      cell: ({ row }) => (
        <Link
          className="text-link underline"
          to={branch.link(`${directory}/${row.original.id}`)}
          state={{ listSearch: state.params.toString() }}
        >
          <bdi>{row.original.full_name}</bdi>
        </Link>
      ),
    },
    {
      accessorKey: 'phone',
      header: t('manage.phone'),
      cell: ({ row }) => <bdi dir="ltr">{row.original.phone}</bdi>,
    },
    {
      accessorKey: 'branch_name',
      header: t('owner.registrationBranch'),
      cell: ({ row }) => <bdi>{branchName(row.original, api.language)}</bdi>,
    },
    {
      accessorKey: 'points_balance',
      header: t(api.programType === 'STAMPS' ? 'owner.totalStampBalance' : 'owner.totalBalance'),
      cell: ({ row }) => (
        <>
          {row.original.points_balance == null ? (
            '—'
          ) : (
            <bdi>{formatInteger(row.original.points_balance, api.language)}</bdi>
          )}
          <VoucherValue value={row.original.voucher_balance} language={api.language} />
        </>
      ),
    },
    {
      accessorKey: 'created_at',
      header: t('owner.registeredAt'),
      cell: ({ row }) => formatDate(row.original.created_at, api.language),
    },
    {
      id: 'actions',
      header: t('owner.actions'),
      cell: ({ row }) => (
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline">
            <Link
              to={branch.link(`${directory}/${row.original.id}`)}
              state={{ listSearch: state.params.toString() }}
            >
              {t('owner.viewCustomer')}
            </Link>
          </Button>
          {row.original.is_active && canRecover && (
            <Button variant="ghost" onClick={() => setRecovery(row.original)}>
              {t('owner.recover')}
            </Button>
          )}
        </div>
      ),
    },
  ]
  const filtered = state.filtered || Boolean(dates.date_from || branch.branchId)
  return (
    <div className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.ownerCustomers')}</h1>
      <ContextActions actions={['register', 'scan', 'qr', 'earn', 'redeem']} />
      {!api.employee && (
        <CustomerMetrics
          period={
            dates.date_from && dates.date_to
              ? { preset: 'CUSTOM_RANGE', start_date: dates.date_from, end_date: dates.date_to }
              : { preset: 'LAST_30_DAYS' }
          }
        />
      )}
      <section className="workspace-panel grid min-w-0 gap-4">
        <div className="flex flex-wrap items-end gap-3">
          <SearchInput
            label={t('owner.customerSearch')}
            value={state.search}
            onChange={(value) => state.setCriterion('search', value, true)}
          />
          <ListSelect
            label={t('owner.customerStatus')}
            value={state.active === undefined ? '' : String(state.active)}
            options={[
              ['', t('owner.allStatuses')],
              ['true', t('owner.enabled')],
              ['false', t('owner.disabled')],
            ]}
            onChange={(value) => state.setCriterion('is_active', value)}
          />
          <ListSelect
            label={t('manage.sortBy')}
            value={state.sort}
            options={availableSorts.map((sort) => [
              sort,
              t(
                sort === 'points_balance' && api.programType === 'STAMPS'
                  ? 'owner.availableStampBalance'
                  : `owner.sort.${sort}`,
              ),
            ])}
            onChange={(value) => state.setCriterion('sort_by', value)}
          />
          <ListSelect
            label={t('billing.direction')}
            value={state.direction}
            options={[
              ['asc', t('billing.asc')],
              ['desc', t('billing.desc')],
            ]}
            onChange={(value) => state.setCriterion('sort_direction', value)}
          />
          <DateFilter controls={state} />
          <Button asChild variant="ghost">
            <Link to={branch.link(directory)}>{t('owner.clearFilters')}</Link>
          </Button>
        </div>
        <BillingTable
          query={query}
          columns={columns}
          state={state}
          label={t('workspace.ownerCustomers')}
          filtered={filtered}
        />
      </section>
      {recovery && canRecover && (
        <Suspense fallback={<AsyncContent state="loading" />}>
          <RecoveryDialog
            key={recovery.id}
            customer={recovery}
            close={() => setRecovery(undefined)}
          />
        </Suspense>
      )}
    </div>
  )
}
