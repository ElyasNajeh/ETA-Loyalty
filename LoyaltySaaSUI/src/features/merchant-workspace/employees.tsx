import { useQuery } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { ListSelect, SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { BillingTable } from '@/features/subscriptions/list-ui'
import { queryPage } from '@/features/subscriptions/list-state'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import {
  branchName,
  hasCoverage,
  useOwnerApi,
  useOwnerBranch,
  useOwnerEntitlement,
  type Schema,
} from './api'
import { InvalidBranch } from './presentation'

type Employee = Schema['EmployeeRow']
const sorts = ['full_name', 'username', 'email', 'created_at'] as const

export function Component() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const entitlement = useOwnerEntitlement()
  const state = useListControls(sorts, 'full_name', 'asc')
  const params = { ...queryPage(state), branch_id: branch.branchId, is_active: state.active }
  const query = useQuery<PageResult<Employee>, ApiError>({
    queryKey: [...api.key, 'employees', 'list', params],
    enabled: !branch.invalid,
    queryFn: ({ signal }) => api.request('/my/employees', { params, signal }),
  })
  const columns: DataColumn<Employee>[] = [
    {
      accessorKey: 'full_name',
      header: t('auth.fullName'),
      cell: ({ row }) => <bdi>{row.original.full_name}</bdi>,
    },
    {
      accessorKey: 'username',
      header: t('auth.username'),
      cell: ({ row }) => <bdi dir="ltr">{row.original.username}</bdi>,
    },
    {
      accessorKey: 'email',
      header: t('auth.email'),
      cell: ({ row }) => (
        <bdi dir="ltr" className="wrap-anywhere">
          {row.original.email}
        </bdi>
      ),
    },
    {
      accessorKey: 'branch_name',
      header: t('owner.branch'),
      cell: ({ row }) => <bdi>{branchName(row.original, api.language)}</bdi>,
    },
    {
      id: 'permissions',
      header: t('owner.permissions'),
      cell: ({ row }) =>
        t('owner.permissionCount', { count: row.original.permissions?.length ?? 0 }),
    },
    {
      id: 'status',
      header: t('owner.accountStatus'),
      cell: ({ row }) => t(row.original.is_active ? 'owner.enabled' : 'owner.disabled'),
    },
    {
      id: 'view',
      header: t('owner.actions'),
      cell: ({ row }) => (
        <Button asChild variant="outline">
          <Link to={branch.link(`/merchant/employees/${row.original.id}`)}>
            {t('owner.viewEmployee')}
          </Link>
        </Button>
      ),
    },
  ]
  return (
    <div className="grid min-w-0 gap-4">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-bold">{t('workspace.ownerEmployees')}</h1>
        {hasCoverage(entitlement.data?.status) && (
          <Button asChild>
            <Link to={branch.link('/merchant/employees/new')}>
              <Plus className="size-4" aria-hidden="true" />
              {t('owner.addEmployee')}
            </Link>
          </Button>
        )}
      </header>
      {entitlement.data && !hasCoverage(entitlement.data.status) && (
        <p role="status">{t('owner.readOnly')}</p>
      )}
      {branch.invalid ? (
        <InvalidBranch />
      ) : (
        <section className="workspace-panel grid gap-4">
          <div className="flex flex-wrap items-end gap-3">
            <SearchInput
              label={t('owner.employeeSearch')}
              value={state.search}
              onChange={(value) => state.setCriterion('search', value, true)}
            />
            <ListSelect
              label={t('owner.accountStatus')}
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
              options={[
                [sorts[0], t('auth.fullName')],
                [sorts[1], t('auth.username')],
                [sorts[2], t('auth.email')],
                [sorts[3], t('owner.created')],
              ]}
              onChange={(value) => state.setCriterion('sort_by', value)}
            />
          </div>
          <BillingTable
            query={query}
            columns={columns}
            state={state}
            label={t('workspace.ownerEmployees')}
            filtered={state.filtered || Boolean(branch.selected)}
          />
        </section>
      )}
    </div>
  )
}
