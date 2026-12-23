import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Button } from '@/components/ui/button'
import { FilterBar, ListSelect, SearchInput } from '@/components/shared/list-controls'
import type { DataColumn } from '@/components/shared/data-table'
import { validEntityId } from '@/features/auth/contracts'
import { type MerchantPage, useMerchant, useMerchantsApi } from '@/features/merchants/api'
import { merchantName, translatedField } from '@/features/merchants/data-format'
import { PageHeader } from '@/features/merchants/presentation'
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
  const { merchantId = '' } = useParams()
  return <PaymentHistory merchant={merchantId} />
}

export function PaymentHistory({ merchant }: { merchant?: string }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useBillingApi()
  const state = useListControls(sorts, 'paid_at')
  const requestedMerchant = state.params.get('merchant_id') ?? undefined
  const method = choice(state.params, 'payment_method', methods)
  const operation = choice(state.params, 'payment_type', operations)
  const scope = {
    merchant_id: merchant ?? (validEntityId(requestedMerchant) ? requestedMerchant : undefined),
    payment_method: method,
    payment_type: operation,
    search: state.search || undefined,
    ...readDates(state.params),
  }
  const params = { ...queryPage(state), ...scope }
  const filtered = Boolean(
    state.search || method || operation || scope.date_from || (!merchant && scope.merchant_id),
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
                className="font-semibold text-primary"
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
      id: 'created_at',
      header: t('billing.recorded'),
      cell: ({ row: { original } }) => (
        <>
          <bdi>{date(original.created_at, language, true)}</bdi>
          <p className="text-xs text-muted-foreground">
            <bdi>{original.recorder_name}</bdi>
          </p>
        </>
      ),
    },
    {
      id: 'notes',
      header: t('billing.notes'),
      cell: ({ row: { original } }) =>
        original.notes ? (
          <details>
            <summary className="cursor-pointer text-sm font-semibold">
              {t('billing.viewNotes')}
            </summary>
            <p dir="auto" className="max-w-64 wrap-anywhere whitespace-pre-line">
              {original.notes}
            </p>
          </details>
        ) : (
          '—'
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
          {!merchant && (
            <MerchantFilter
              selected={scope.merchant_id}
              update={(value) => state.setCriterion('merchant_id', value)}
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
          <ListSelect
            label={t('billing.method')}
            value={method ?? ''}
            options={[
              ['', t('billing.all')],
              ...methods.map((item): [string, string] => [item, t(`billing.methods.${item}`)]),
            ]}
            onChange={(value) => state.setCriterion('payment_method', value)}
          />
          <DateFilter controls={state} />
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

function MerchantFilter({
  selected,
  update,
}: {
  selected: string | undefined
  update: (id: string) => void
}) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useMerchantsApi()
  const { data: merchant } = useMerchant(selected ?? '')
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const params = {
    page,
    page_size: 10,
    search: search || undefined,
    sort_by: 'name',
    sort_language: language,
  }
  const query = useQuery<MerchantPage, ApiError>({
    queryKey: [...api.lists, 'payment-filter', params],
    enabled: open,
    queryFn: ({ signal }) => api.request('/merchants', { params, signal }),
  })
  return (
    <details
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
      className="max-w-xs"
    >
      <summary className="cursor-pointer rounded-lg border border-border-strong p-2.5 text-sm font-semibold">
        {merchant ? (
          <bdi>{merchantName(merchant, language)}</bdi>
        ) : (
          t(selected ? 'billing.merchantFiltered' : 'billing.chooseMerchant')
        )}
      </summary>
      {open && (
        <div className="grid gap-2 p-2">
          <SearchInput
            label={t('billing.searchMerchant')}
            value={search}
            onChange={(value) => {
              setSearch(value)
              setPage(1)
            }}
          />
          <QuerySection query={query}>
            {(data) => (
              <>
                {!data.items.length && (
                  <p className="text-sm text-muted-foreground">{t('billing.noRecords')}</p>
                )}
                {data.items.map((item) => (
                  <Button
                    key={item.id}
                    variant="ghost"
                    aria-pressed={selected === item.id}
                    className="justify-start"
                    onClick={() => {
                      update(item.id)
                      setOpen(false)
                    }}
                  >
                    <bdi>{merchantName(item, language)}</bdi>
                  </Button>
                ))}
                {data.total_pages > 1 && (
                  <div className="flex flex-wrap gap-1">
                    <Button
                      variant="outline"
                      disabled={page <= 1}
                      onClick={() => setPage(page - 1)}
                    >
                      {t('billing.previous')}
                    </Button>
                    <Button
                      variant="outline"
                      disabled={page >= data.total_pages}
                      onClick={() => setPage(page + 1)}
                    >
                      {t('billing.next')}
                    </Button>
                  </div>
                )}
              </>
            )}
          </QuerySection>
          {selected && (
            <Button
              variant="outline"
              onClick={() => {
                update('')
                setOpen(false)
              }}
            >
              {t('billing.allMerchants')}
            </Button>
          )}
        </div>
      )}
    </details>
  )
}
