import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Button } from '@/components/ui/button'
import { FilterBar, ListSelect } from '@/components/shared/list-controls'
import type { DataColumn } from '@/components/shared/data-table'
import { validEntityId } from '@/features/auth/contracts'
import { translatedField } from '@/features/merchants/data-format'
import { PageHeader } from '@/features/merchants/presentation'
import { TenantFilters } from '@/features/merchants/tenant-filters'
import { usePreferences } from '@/features/preferences/context'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import { formatInteger } from '@/lib/format'
import {
  base,
  merchantBillingPath,
  type PageResult,
  type Payment,
  type PaymentSummary,
  useBillingApi,
} from './api'
import { adjustment, date, money } from './format'
import { BillingTable, DateFilter, ListCriteria, Metrics, QuerySection } from './list-ui'
import { choice, methods, operations, queryPage, readDates } from './list-state'
import { ReceiptButton } from './receipt-button'

const sorts = ['paid_at', 'amount', 'created_at'] as const

export function Component() {
  const { t } = useTranslation()
  return (
    <div className="grid gap-4">
      <PageHeader title={t('workspace.payments')} description={t('billing.paymentsHelp')} />
      <PaymentHistory />
    </div>
  )
}

export function MerchantPayments() {
  const { merchantId = '', branchId } = useParams()
  return <PaymentHistory merchant={merchantId} branch={branchId} />
}

export function PaymentHistory({ merchant, branch }: { merchant?: string; branch?: string }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useBillingApi()
  const state = useListControls(sorts, 'paid_at')
  const requestedMerchant = state.params.get('merchant_id') ?? undefined
  const requestedBranch = state.params.get('branch_id') ?? undefined
  const requestedBatch = state.params.get('batch_id') ?? undefined
  const method = choice(state.params, 'payment_method', methods)
  const operation = choice(state.params, 'payment_type', operations)
  const scope = {
    merchant_id: merchant ?? (validEntityId(requestedMerchant) ? requestedMerchant : undefined),
    branch_id: branch ?? (validEntityId(requestedBranch) ? requestedBranch : undefined),
    batch_id: validEntityId(requestedBatch) ? requestedBatch : undefined,
    payment_method: method,
    payment_type: operation,
    search: state.search || undefined,
    ...readDates(state.params),
  }
  const params = { ...queryPage(state), ...scope }
  const filtered = Boolean(
    state.search ||
    method ||
    operation ||
    scope.date_from ||
    (!merchant && scope.merchant_id) ||
    (!branch && scope.branch_id) ||
    scope.batch_id,
  )
  const query = useQuery<PageResult<Payment>, ApiError>({
    queryKey: [...api.payments, 'rows', params],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => api.request(`${base}/payments`, { params, signal }),
  })
  const summary = useQuery<PaymentSummary, ApiError>({
    queryKey: [...api.payments, 'summary', scope],
    queryFn: ({ signal }) => api.request(`${base}/payments/summary`, { params: scope, signal }),
  })
  const columns: DataColumn<Payment>[] = [
    ...(!merchant
      ? ([
          {
            id: 'merchant',
            header: t('billing.merchant'),
            cell: ({ row: { original } }) => (
              <Link
                className="font-semibold text-link underline-offset-4 hover:underline"
                to={`${merchantBillingPath(original.merchant_id)}/payments`}
              >
                <bdi>
                  {translatedField(original.name, original.name_ar, original.name_en, language) ??
                    original.name}
                </bdi>
              </Link>
            ),
          },
        ] satisfies DataColumn<Payment>[])
      : []),
    {
      id: 'branch',
      header: t('billing.branch'),
      cell: ({ row: { original } }) => (
        <bdi>
          {translatedField(
            original.branch_name,
            original.branch_name_ar ?? null,
            original.branch_name_en ?? null,
            language,
          ) ?? t('billing.sharedHistorical')}
        </bdi>
      ),
    },
    {
      id: 'operation',
      header: t('billing.operation'),
      cell: ({ row: { original } }) => (
        <>
          {t(`billing.operationTypes.${original.payment_type}`)}
          <p className="text-xs text-muted-foreground">
            {t(`billing.methods.${original.payment_method}`)}
          </p>
        </>
      ),
    },
    {
      id: 'amount',
      header: t('billing.amountPaid'),
      cell: ({ row: { original } }) => {
        const change = adjustment(original.original_amount, original.amount)
        return (
          <>
            <bdi className="font-bold">{money(original.amount, language)}</bdi>
            {original.original_amount != null && (
              <p className="text-xs text-muted-foreground">
                {t('billing.originalPrice')} <bdi>{money(original.original_amount, language)}</bdi>
              </p>
            )}
            {change && (
              <p className="text-xs text-muted-foreground">
                {t(change.decrease ? 'billing.discount' : 'billing.adjustment')}{' '}
                <bdi>{money(change.amount, language)}</bdi>
              </p>
            )}
          </>
        )
      },
    },
    {
      id: 'paid_at',
      header: t('billing.paidOn'),
      cell: ({ row: { original } }) => date(original.paid_at, language),
    },
    {
      id: 'details',
      header: t('billing.paymentDetails'),
      cell: ({ row: { original } }) => (
        <details>
          <summary className="cursor-pointer text-sm font-semibold">
            {t('billing.paymentDetails')}
          </summary>
          <div className="max-w-64 space-y-1 text-xs">
            <p>
              {t('billing.recorded')}{' '}
              <bdi>
                {original.recorder_name} ? {date(original.created_at, language, true)}
              </bdi>
            </p>
            {original.notes && (
              <p dir="auto" className="wrap-anywhere whitespace-pre-line">
                {original.notes}
              </p>
            )}
            {original.batch_id && (
              <Link
                className="font-semibold text-link underline"
                to={`/admin/payments?batch_id=${original.batch_id}`}
              >
                {t('billing.batchCheckout')}
              </Link>
            )}
          </div>
        </details>
      ),
    },
    {
      id: 'receipt',
      header: t('billing.receiptColumn'),
      cell: ({ row: { original } }) => <ReceiptButton payment={original.id} />,
    },
  ]
  return (
    <div className="grid gap-4">
      {scope.batch_id && (
        <div>
          <ReceiptButton payment={scope.batch_id} batch />
        </div>
      )}
      <QuerySection query={summary}>
        {(data) => (
          <div aria-busy={summary.isPlaceholderData || undefined}>
            <Metrics
              values={[
                [t('billing.totalReceived'), money(data.total, language)],
                [t('billing.paymentCount'), formatInteger(data.count, language)],
                [t('billing.cashTotal'), money(data.cash, language)],
                [t('billing.bankTotal'), money(data.bank_transfer, language)],
              ]}
            />
          </div>
        )}
      </QuerySection>
      <section className="account-card min-w-0">
        <FilterBar>
          <ListCriteria controls={state} sorts={sorts} />
          <ListSelect
            label={t('billing.method')}
            value={method ?? ''}
            options={[
              ['', t('billing.all')],
              ...methods.map((item): [string, string] => [item, t(`billing.methods.${item}`)]),
            ]}
            onChange={(value) => state.setCriterion('payment_method', value)}
          />
          <details>
            <summary className="cursor-pointer p-2 font-semibold">
              {t('billing.advancedFilters')}
            </summary>
            <div className="flex flex-wrap items-end gap-2 p-2">
              {!branch && (
                <TenantFilters
                  merchant={scope.merchant_id}
                  branch={scope.branch_id}
                  onMerchant={
                    merchant
                      ? undefined
                      : (value) => state.setCriteria({ merchant_id: value, branch_id: '' })
                  }
                  onBranch={(value) => state.setCriterion('branch_id', value)}
                />
              )}
              <ListSelect
                label={t('billing.operation')}
                value={operation ?? ''}
                options={[
                  ['', t('billing.all')],
                  ...operations.map((item): [string, string] => [
                    item,
                    t(`billing.operationTypes.${item}`),
                  ]),
                ]}
                onChange={(value) => state.setCriterion('payment_type', value)}
              />
              <DateFilter controls={state} />
            </div>
          </details>
          {filtered && (
            <Button variant="ghost" onClick={state.reset}>
              {t('manage.resetFilters')}
            </Button>
          )}
        </FilterBar>
        <BillingTable
          query={query}
          columns={columns}
          filtered={filtered}
          state={state}
          label={t('workspace.payments')}
        />
      </section>
    </div>
  )
}
