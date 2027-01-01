import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { ArrowDownLeft, ArrowUpRight, Coins, ReceiptText, Wallet } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { DataColumn } from '@/components/shared/data-table'
import {
  ActiveFilters,
  AdvancedFilters,
  FilterBar,
  ListSelect,
  SearchInput,
} from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { WorkspaceDialog } from '@/components/shared/workspace-dialog'
import { StatGrid } from '@/features/dashboard/sections'
import { BillingTable, DateFilter } from '@/features/subscriptions/list-ui'
import { choice, queryPage, readDates } from '@/features/subscriptions/list-state'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import { formatCurrency, formatDate, formatInteger } from '@/lib/format'
import { branchName, useOwnerApi, useOwnerBranch, type Schema } from './api'
import { ContextActions } from './operation-actions'
import { InvalidBranch } from './presentation'
import { transactionLabel } from './loyalty-input'

type Transaction = Schema['TransactionResponse']
const sorts = ['created_at', 'points_delta'] as const
const units = ['POINTS', 'STAMPS'] as const
const kinds = ['EARN', 'REDEEM', 'REVERSAL'] as const

export function Component() {
  const { t } = useTranslation()
  const branch = useOwnerBranch()
  if (branch.invalid) return <InvalidBranch />
  return (
    <div className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.ownerTransactions')}</h1>
      <ContextActions actions={['scan', 'earn', 'redeem']} />
      <TransactionHistory key={branch.branchId ?? 'all'} />
    </div>
  )
}

export function TransactionHistory({ customerId }: { customerId?: string }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const state = useListControls(sorts, 'created_at')
  const dates = readDates(state.params)
  const kind = choice(state.params, 'type', kinds)
  const unit = choice(state.params, 'unit', units)
  const customer = (state.params.get('customer') ?? '').trim().slice(0, 255)
  const actor = (state.params.get('actor') ?? '').trim().slice(0, 255)
  const reference = { name: 'search', label: t('owner.referenceSearch'), value: state.search }
  const primarySearch = customerId
    ? reference
    : { name: 'customer', label: t('owner.customerNameSearch'), value: customer }
  const advanced = [
    ...(!customerId ? [reference] : []),
    ...(!api.employee ? [{ name: 'actor', label: t('owner.actorSearch'), value: actor }] : []),
    {
      name: 'unit',
      label: t('owner.filterUnit'),
      value: unit ?? '',
      options: [
        ['', t('owner.allTypes')],
        ...units.map((item): [string, string] => [item, t(`owner.unit.${item}`)]),
      ] as [string, string][],
    },
  ]
  const invalidReference = !!state.search && !/^[a-f0-9-]{1,36}$/i.test(state.search)
  const params = {
    ...queryPage(state),
    sort_by: state.sort,
    ...dates,
    customer_id: customerId,
    branch_id: branch.branchId,
    transaction_type: kind,
    program_type: unit,
    customer_search: customerId ? undefined : customer || undefined,
    actor_search: api.employee ? undefined : actor || undefined,
    include_labels: !api.employee,
    include_customer_names: api.employee || undefined,
    include_summary: !customerId,
  }
  const query = useQuery<Schema['TransactionsPage'], ApiError>({
    queryKey: [...api.key, 'transactions', params],
    enabled: !invalidReference,
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => api.request('/my/loyalty/transactions', { signal, params }),
  })
  const [selected, setSelected] = useState<Transaction>()
  const count = (value: number | string) => formatInteger(value, api.language)
  const columns: DataColumn<Transaction>[] = [
    ...(!api.employee
      ? [
          {
            accessorKey: 'id',
            header: t('owner.reference'),
            cell: ({ row }) => <bdi title={row.original.id}>{row.original.id.slice(0, 8)}</bdi>,
          } satisfies DataColumn<Transaction>,
        ]
      : []),
    ...(!customerId
      ? [
          {
            accessorKey: 'customer_name',
            header: t('owner.customer'),
            cell: ({ row }) =>
              api.employee ? (
                <bdi>{row.original.customer_name ?? '—'}</bdi>
              ) : (
                <Link
                  className="text-link underline"
                  to={branch.link(`/merchant/customers/${row.original.customer_id}`)}
                >
                  <bdi>{row.original.customer_name}</bdi>
                </Link>
              ),
          } satisfies DataColumn<Transaction>,
        ]
      : []),
    {
      accessorKey: 'transaction_type',
      header: t('owner.transactionType'),
      cell: ({ row }) =>
        t(transactionLabel(row.original.transaction_type, row.original.program_type, row.original)),
    },
    {
      accessorKey: 'points_delta',
      header: t('owner.loyaltyMovement'),
      cell: ({ row }) => {
        const delta = BigInt(row.original.points_delta)
        return (
          <bdi className={delta > 0n ? 'font-semibold text-link' : 'font-semibold'}>
            {delta > 0n ? '+' : ''}
            {count(delta.toString())} {t(`owner.unit.${row.original.program_type ?? 'POINTS'}`)}
          </bdi>
        )
      },
    },
    {
      accessorKey: 'purchase_amount',
      header: t('owner.transactionPurchase'),
      cell: ({ row }) => purchaseAmount(row.original),
    },
    {
      accessorKey: 'branch_name',
      header: t('owner.branch'),
      cell: ({ row }) => (
        <bdi>
          {row.original.branch_name
            ? branchName({ ...row.original, branch_name: row.original.branch_name }, api.language)
            : '—'}
        </bdi>
      ),
    },
    {
      accessorKey: 'actor_name',
      header: t('owner.actor'),
      cell: ({ row }) => <bdi>{row.original.actor_name ?? '—'}</bdi>,
    },
    {
      accessorKey: 'created_at',
      header: t('owner.registeredAt'),
      cell: ({ row }) => formatDate(row.original.created_at, api.language, true),
    },
    {
      id: 'details',
      header: t('owner.actions'),
      cell: ({ row }) => (
        <Button variant="outline" onClick={() => setSelected(row.original)}>
          {t('owner.details')}
        </Button>
      ),
    },
  ]
  const visibleColumns = api.employee
    ? columns.filter(
        (column) =>
          !('accessorKey' in column) ||
          !['branch_name', 'actor_name'].includes(String(column.accessorKey)),
      )
    : columns
  const summary = query.data?.summary
  function purchaseAmount(transaction: Transaction) {
    return transaction.purchase_amount == null
      ? t('owner.purchaseUnavailable')
      : formatCurrency(transaction.purchase_amount, transaction.currency, api.language)
  }
  return (
    <section className="workspace-panel grid min-w-0 gap-4">
      {summary && query.data && !invalidReference && (
        <StatGrid
          stats={[
            {
              label: t('owner.totalTransactions'),
              value: count(query.data.total),
              icon: ReceiptText,
            },
            {
              label: t(summary.program_type === 'STAMPS' ? 'owner.earnedStamps' : 'owner.earned'),
              value: count(summary.earned_points),
              icon: ArrowUpRight,
            },
            {
              label: t(
                summary.program_type === 'STAMPS' ? 'owner.redeemedStamps' : 'owner.redeemed',
              ),
              value: count(summary.redeemed_points),
              icon: ArrowDownLeft,
            },
            {
              label: t(
                summary.program_type === 'STAMPS' ? 'owner.netStampMovement' : 'owner.netMovement',
              ),
              value: count(summary.net_points),
              icon: Coins,
            },
            ...(summary.recorded_purchases ?? []).map(({ currency, total_amount }) => ({
              label: t('owner.recordedPurchases', { currency }),
              value: formatCurrency(total_amount, currency, api.language),
              icon: Wallet,
            })),
          ]}
        />
      )}
      {summary && (
        <p className="text-sm text-muted-foreground">
          {t('owner.transactionMetricScope')}{' '}
          {t('owner.summaryUnit', { unit: t(`owner.unit.${summary.program_type ?? 'POINTS'}`) })}
        </p>
      )}
      <FilterBar>
        <SearchInput
          label={primarySearch.label}
          value={primarySearch.value}
          onChange={(value) => state.setCriterion(primarySearch.name, value, true)}
        />
        <ListSelect
          label={t('owner.transactionType')}
          value={kind ?? ''}
          options={[
            ['', t('owner.allTypes')],
            ...kinds.map((item): [string, string] => [
              item,
              t(transactionLabel(item, unit ?? summary?.program_type ?? api.programType)),
            ]),
          ]}
          onChange={(value) => state.setCriterion('type', value)}
        />
        <ListSelect
          label={t('manage.sortBy')}
          value={state.sort}
          options={sorts.map((sort) => [
            sort,
            t(sort === 'points_delta' ? 'owner.loyaltyMovement' : `owner.sort.${sort}`),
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
        <AdvancedFilters fields={advanced} apply={state.setCriteria} />
      </FilterBar>
      <ActiveFilters
        filters={[
          ...advanced
            .filter(({ value }) => value)
            .map(({ name, label, value }) => ({
              id: name,
              label: `${label} · ${name === 'unit' ? t(`owner.unit.${value}`) : value}`,
              clear: () => state.setCriterion(name, ''),
            })),
          ...(kind
            ? [
                {
                  id: 'type',
                  label: t(transactionLabel(kind, unit ?? api.programType)),
                  clear: () => state.setCriterion('type', ''),
                },
              ]
            : []),
          ...(primarySearch.value
            ? [
                {
                  id: primarySearch.name,
                  label: primarySearch.value,
                  clear: () => state.setCriterion(primarySearch.name, ''),
                },
              ]
            : []),
        ]}
        canReset={['date_from', 'date_to', 'sort_by', 'sort_direction', 'page_size'].some((key) =>
          state.params.has(key),
        )}
        reset={() =>
          state.setCriteria(
            Object.fromEntries(
              [
                'search',
                'actor',
                'customer',
                'type',
                'unit',
                'sort_by',
                'sort_direction',
                'date_from',
                'date_to',
                'page_size',
              ].map((key) => [key, '']),
            ),
          )
        }
      />
      {invalidReference ? (
        <p role="alert">{t('owner.invalidReference')}</p>
      ) : (
        <BillingTable
          query={query}
          columns={visibleColumns}
          state={state}
          label={t('workspace.ownerTransactions')}
          filtered={
            state.filtered ||
            Boolean(
              kind ||
              unit ||
              dates.date_from ||
              dates.date_to ||
              actor ||
              customer ||
              branch.branchId,
            )
          }
        />
      )}
      {selected && (
        <WorkspaceDialog close={() => setSelected(undefined)} title={t('owner.details')}>
          <p className="mb-3">
            {t(transactionLabel(selected.transaction_type, selected.program_type, selected))}
          </p>
          <dl className="grid gap-2 text-sm">
            <div>
              <dt>{t('owner.reference')}</dt>
              <dd className="font-mono wrap-anywhere">
                <bdi>{selected.id}</bdi>
              </dd>
            </div>
            <div>
              <dt>{t('owner.balanceBefore')}</dt>
              <dd>{count(selected.balance_before)}</dd>
            </div>
            <div>
              <dt>{t('owner.transactionBalanceAfter')}</dt>
              <dd>
                {count(selected.balance_after)}{' '}
                {t(`owner.unit.${selected.program_type ?? 'POINTS'}`)}
              </dd>
            </div>
            {selected.purchase_quantity != null && (
              <div>
                <dt className="text-muted-foreground">{t('owner.purchaseQuantity')}</dt>
                <dd>{formatInteger(selected.purchase_quantity, api.language)}</dd>
              </div>
            )}
            {selected.product_snapshot && selected.product_snapshot.length > 0 && (
              <div>
                <dt>{t('owner.eligibleProducts')}</dt>
                <dd>
                  <ul>
                    {selected.product_snapshot.map((product) => (
                      <li key={product.product_id}>
                        <bdi>{api.language === 'ar' ? product.name_ar : product.name_en}</bdi> ·{' '}
                        {count(product.quantity)}
                      </li>
                    ))}
                  </ul>
                </dd>
              </div>
            )}
            <div>
              <dt>{t('owner.transactionPurchase')}</dt>
              <dd>{purchaseAmount(selected)}</dd>
            </div>
            {selected.reward_snapshot && (
              <div>
                <dt>{t('owner.reward')}</dt>
                <dd>
                  <bdi>{selected.reward_snapshot.name}</bdi>
                  {selected.reward_snapshot.redeemed_value && (
                    <bdi className="block">
                      {formatCurrency(
                        selected.reward_snapshot.redeemed_value,
                        selected.currency,
                        api.language,
                      )}
                    </bdi>
                  )}
                </dd>
              </div>
            )}
            {selected.reversal_reason && (
              <div>
                <dt>{t('owner.reversalReason')}</dt>
                <dd className="wrap-anywhere" dir="auto">
                  {selected.reversal_reason}
                </dd>
              </div>
            )}
            {selected.reversed_transaction_id && (
              <div>
                <dt>{t('owner.originalReference')}</dt>
                <dd className="wrap-anywhere">
                  <bdi>{selected.reversed_transaction_id}</bdi>
                </dd>
              </div>
            )}
          </dl>
          <Button className="mt-4" variant="ghost" onClick={() => setSelected(undefined)}>
            {t('actions.close')}
          </Button>
        </WorkspaceDialog>
      )}
    </section>
  )
}
