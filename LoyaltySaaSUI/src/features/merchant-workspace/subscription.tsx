import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { useListControls } from '@/hooks/use-list-controls'
import { BillingTable } from '@/features/subscriptions/list-ui'
import { queryPage } from '@/features/subscriptions/list-state'
import type { ApiError } from '@/lib/api/errors'
import { formatCurrency, formatDate } from '@/lib/format'
import { useOwnerApi, useOwnerBranch, type Schema } from './api'
import { OwnerBranchTable } from './branches'
import { InvalidBranch } from './presentation'

type Payment = Schema['PaymentView']

function Payments() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const state = useListControls(['paid_at'] as const, 'paid_at')
  const params = { ...queryPage(state), branch_id: branch.branchId }
  const query = useQuery<PageResult<Payment>, ApiError>({
    queryKey: [...api.key, 'payments', params],
    enabled: !branch.invalid,
    queryFn: ({ signal }) => api.request('/my/subscription/payments', { params, signal }),
  })
  const columns: DataColumn<Payment>[] = [
    {
      accessorKey: 'paid_at',
      header: t('owner.paymentDate'),
      cell: ({ row }) => formatDate(row.original.paid_at, api.language),
    },
    {
      accessorKey: 'payment_type',
      header: t('owner.operation'),
      cell: ({ row }) => t(`billing.operationTypes.${row.original.payment_type}`),
    },
    {
      accessorKey: 'payment_method',
      header: t('billing.method'),
      cell: ({ row }) => t(`billing.methods.${row.original.payment_method}`),
    },
    {
      accessorKey: 'amount',
      header: t('owner.paid'),
      cell: ({ row }) => <bdi>{formatCurrency(row.original.amount, 'USD', api.language)}</bdi>,
    },
  ]
  return (
    <BillingTable
      query={query}
      columns={columns}
      state={state}
      label={t('owner.paymentHistory')}
      filtered={Boolean(branch.branchId)}
    />
  )
}

export function Component() {
  const { t } = useTranslation()
  const branch = useOwnerBranch()
  const [params] = useSearchParams()
  const payments = params.get('view') === 'payments'
  return (
    <div className="grid min-w-0 gap-4">
      <header>
        <h1 className="text-2xl font-bold">{t('workspace.ownerSubscription')}</h1>
        <p className="text-sm text-muted-foreground">{t('owner.subscriptionHelp')}</p>
      </header>
      <nav
        className="flex flex-wrap gap-4 border-b border-border pb-2 text-sm"
        aria-label={t('workspace.ownerSubscription')}
      >
        <Link
          className="text-link aria-[current=page]:font-bold"
          aria-current={!payments ? 'page' : undefined}
          to={branch.link('/merchant/subscription')}
        >
          {t('owner.coverage')}
        </Link>
        <Link
          className="text-link aria-[current=page]:font-bold"
          aria-current={payments ? 'page' : undefined}
          to={{
            search: new URLSearchParams({
              view: 'payments',
              ...(branch.selected ? { branch: branch.selected } : {}),
            }).toString(),
          }}
        >
          {t('owner.paymentHistory')}
        </Link>
      </nav>
      {branch.invalid ? (
        <InvalidBranch />
      ) : payments ? (
        <section className="workspace-panel">
          <Payments />
        </section>
      ) : (
        <OwnerBranchTable subscription />
      )}
    </div>
  )
}
