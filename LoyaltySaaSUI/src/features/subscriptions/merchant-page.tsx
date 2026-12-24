import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { FilterBar, ListSelect } from '@/components/shared/list-controls'
import type { DataColumn } from '@/components/shared/data-table'
import { Button } from '@/components/ui/button'
import { usePreferences } from '@/features/preferences/context'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import {
  base,
  merchantBillingApi,
  merchantBillingPath,
  type PageResult,
  type Period,
  useBillingApi,
} from './api'
import { BatchForm } from './batch-form'
import { BranchCoverage } from './branch-coverage'
import { adjustment, date, money, usdCents } from './format'
import { BillingTable, DateFilter, ListCriteria, QuerySection } from './list-ui'
import { choice, plans, queryPage, readDates } from './list-state'
import { BranchSubscriptions } from './subscription-list'

export function MerchantSubscription() {
  const { merchantId = '' } = useParams()
  const { t } = useTranslation()
  const api = useBillingApi()
  const [batch, setBatch] = useState(false)
  const workspace = useQuery<{ business_date: string }, ApiError>({
    queryKey: [...api.merchant(merchantId), 'batch-workspace'],
    enabled: batch,
    queryFn: ({ signal }) => api.request(`${merchantBillingApi(merchantId)}/workspace`, { signal }),
  })
  return (
    <div className="grid gap-3">
      {batch ? (
        <QuerySection query={workspace}>
          {(data) => (
            <BatchForm
              merchant={merchantId}
              today={data.business_date}
              close={() => setBatch(false)}
            />
          )}
        </QuerySection>
      ) : (
        <div>
          <Button onClick={() => setBatch(true)}>{t('billing.batchCheckout')}</Button>
        </div>
      )}
      <BranchSubscriptions merchant={merchantId} />
    </div>
  )
}

const historySorts = ['starts_at', 'expires_at', 'created_at'] as const
export function SubscriptionHistory() {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const { merchantId = '', branchId } = useParams()
  const api = useBillingApi()
  const state = useListControls(historySorts, 'starts_at')
  const plan = choice(state.params, 'subscription_type', plans)
  const filters = {
    ...queryPage(state),
    ...readDates(state.params),
    merchant_id: merchantId,
    branch_id: branchId,
    subscription_type: plan,
  }
  const query = useQuery<PageResult<Period>, ApiError>({
    queryKey: [...api.periods, merchantId, 'history', filters],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => api.request(`${base}/periods`, { signal, params: filters }),
  })
  const columns: DataColumn<Period>[] = [
    {
      id: 'plan',
      header: t('billing.planLabel'),
      cell: ({ row: { original } }) => t(`billing.plan.${original.subscription_type}`),
    },
    {
      id: 'starts_at',
      header: t('billing.starts'),
      cell: ({ row: { original } }) => date(original.starts_at, language, true),
    },
    {
      id: 'expires_at',
      header: t('billing.expires'),
      cell: ({ row: { original } }) => date(original.expires_at, language, true),
    },
    {
      id: 'coverage',
      header: t('billing.branches'),
      cell: ({ row: { original } }) => (
        <CoverageDisclosure merchant={merchantId} period={original} />
      ),
    },
    {
      id: 'price',
      header: t('billing.finalPrice'),
      cell: ({ row: { original } }) => {
        const change = adjustment(original.original_price, original.final_price)
        return (
          <>
            <bdi>{money(original.final_price, language)}</bdi>
            {original.branch_count > 1 && (
              <p className="text-xs text-muted-foreground">{t('billing.sharedHistorical')}</p>
            )}
            {original.original_price != null && (
              <p className="text-xs text-muted-foreground">
                {t('billing.originalPrice')} <bdi>{money(original.original_price, language)}</bdi>
              </p>
            )}
            {change && (
              <p className="text-xs text-muted-foreground">
                {t(change.decrease ? 'billing.discount' : 'billing.adjustment')}{' '}
                <bdi>{money(change.amount, language)}</bdi>
              </p>
            )}
            {original.subscription_type !== 'TRIAL' &&
              ['base_price', 'extra_branch_price'].some(
                (key) => key in original.pricing_snapshot,
              ) && (
                <details>
                  <summary className="cursor-pointer text-sm">{t('billing.priceSnapshot')}</summary>
                  {(['base_price', 'extra_branch_price'] as const).map((key) => {
                    const value = original.pricing_snapshot[key]
                    return typeof value === 'string' && usdCents(value) !== undefined ? (
                      <p key={key} className="text-xs">
                        <bdi>{money(value, language)}</bdi> {t(`billing.snapshot.${key}`)}
                      </p>
                    ) : null
                  })}
                </details>
              )}
          </>
        )
      },
    },
    {
      id: 'payments',
      header: t('workspace.payments'),
      cell: ({ row: { original } }) =>
        original.subscription_type === 'TRIAL' ? (
          <span className="text-sm text-muted-foreground">{t('billing.noTrialPayment')}</span>
        ) : (
          <Button variant="outline" asChild>
            <Link to={`${merchantBillingPath(merchantId)}/payments?search=${original.id}`}>
              {t('billing.relatedPayments')}
            </Link>
          </Button>
        ),
    },
  ]
  const filtered = Boolean(plan || state.search || filters.date_from)
  return (
    <section className="account-card min-w-0">
      <FilterBar>
        <ListCriteria controls={state} sorts={historySorts} />
        <ListSelect
          label={t('billing.planLabel')}
          value={plan ?? ''}
          onChange={(value) => state.setCriterion('subscription_type', value)}
          options={[
            ['', t('billing.all')],
            ...plans.map((item): [string, string] => [item, t(`billing.plan.${item}`)]),
          ]}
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
        state={state}
        filtered={filtered}
        label={t('billing.history')}
      />
    </section>
  )
}

function CoverageDisclosure({ merchant, period }: { merchant: string; period: Period }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-semibold">
        {t('billing.branchCount', { count: period.branch_count })}
      </summary>
      {open && <BranchCoverage merchant={merchant} period={period.id} />}
    </details>
  )
}
