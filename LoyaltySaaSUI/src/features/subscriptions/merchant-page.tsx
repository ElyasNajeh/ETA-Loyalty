import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { FilterBar, ListSelect } from '@/components/shared/list-controls'
import type { DataColumn } from '@/components/shared/data-table'
import { Button } from '@/components/ui/button'
import { validEntityId } from '@/features/auth/contracts'
import { branchApi, useMerchant, useMerchantsApi, type Branch } from '@/features/merchants/api'
import { translatedField } from '@/features/merchants/data-format'
import { usePreferences } from '@/features/preferences/context'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import {
  base,
  merchantBillingApi,
  merchantBillingPath,
  type Confirmed,
  type PageResult,
  type Period,
  type Pricing,
  type Workspace,
  useBillingApi,
} from './api'
import { BranchCoverage } from './branch-coverage'
import { adjustment, date, money, usdCents } from './format'
import { BillingTable, DateFilter, ListCriteria, QuerySection } from './list-ui'
import { choice, plans, queryPage, readDates } from './list-state'
import { PaidForm, type PaidAction } from './paid-form'
import { ReceiptButton } from './receipt-button'
import { TrialForm } from './trial-form'

export function MerchantSubscription() {
  const { merchantId = '' } = useParams()
  const api = useBillingApi()
  const query = useQuery<Workspace, ApiError>({
    queryKey: [...api.merchant(merchantId), 'workspace'],
    queryFn: ({ signal }) => api.request(`${merchantBillingApi(merchantId)}/workspace`, { signal }),
  })
  return (
    <QuerySection query={query}>
      {(workspace) => <CurrentCoverage merchant={merchantId} workspace={workspace} />}
    </QuerySection>
  )
}

type Action = PaidAction | { type: 'trial' } | { type: 'extension' }

function CurrentCoverage({ merchant, workspace }: { merchant: string; workspace: Workspace }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useBillingApi()
  const merch = useMerchantsApi()
  const cache = useQueryClient()
  const [params, setParams] = useSearchParams()
  const { data: identity } = useMerchant(merchant)
  const linkedBranch = params.get('branch') ?? undefined
  const branch = useQuery<Branch, ApiError>({
    enabled: validEntityId(linkedBranch),
    queryKey: merch.branch(merchant, linkedBranch ?? ''),
    queryFn: ({ signal }) => merch.request(branchApi(merchant, linkedBranch), { signal }),
  })
  const [action, setAction] = useState<Action | undefined>(() =>
    params.get('action') === 'purchase'
      ? { type: 'purchase', paymentType: workspace.purchase_type }
      : undefined,
  )
  const [result, setResult] = useState<Confirmed>()
  const [page, setPage] = useState(1)
  const period =
    workspace.status === 'ACTIVE' || workspace.status === 'TRIAL' ? workspace.period : null
  const requestPath = merchantBillingPath(merchant)
  const pricing = useQuery<Pricing, ApiError>({
    queryKey: api.prices,
    enabled: action?.type === 'trial',
    queryFn: ({ signal }) => api.request(`${base}/settings`, { signal }),
  })
  const future = useQuery<PageResult<Period>, ApiError>({
    queryKey: [...api.periods, merchant, 'scheduled', page],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) =>
      api.request(`${base}/periods`, {
        signal,
        params: {
          merchant_id: merchant,
          scheduled: true,
          page,
          page_size: 20,
          sort_direction: 'asc',
        },
      }),
  })

  function updated(payment?: Confirmed) {
    setResult(payment)
    setAction(undefined)
    // Keep the branch reference available for a separate prepaid-period upgrade.
    if (params.has('action'))
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous)
          next.delete('action')
          return next
        },
        { replace: true },
      )
    for (const key of [
      api.merchant(merchant),
      api.periods,
      api.statusLists,
      api.summary,
      [...merch.detail(merchant), 'subscription'],
      ...(payment ? [api.payments] : []),
    ]) {
      void cache.invalidateQueries({ queryKey: key })
    }
    toast.success(t(payment ? 'billing.paymentSaved' : 'billing.trialSaved'))
  }

  function close() {
    setAction(undefined)
    if (params.has('action'))
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous)
          next.delete('action')
          return next
        },
        { replace: true },
      )
  }

  function upgrade(target: Period) {
    const item = branch.data
    const name =
      item && (translatedField(item.name, item.name_ar, item.name_en, language) ?? item.name)
    setAction({
      type: 'upgrade',
      period: target,
      preselect: item && name ? { [item.id]: name } : undefined,
    })
    setResult(undefined)
  }

  return (
    <div className="grid gap-4">
      {result && (
        <section className="account-card flex flex-wrap items-center gap-3" role="status">
          <p className="font-semibold">{t('billing.paymentSaved')}</p>
          <ReceiptButton payment={result.payment.id} />
          <Button asChild variant="ghost">
            <Link to={`${requestPath}/payments`}>{t('workspace.payments')}</Link>
          </Button>
        </section>
      )}
      {action &&
        (action.type === 'trial' || action.type === 'extension' ? (
          action.type === 'extension' ? (
            <TrialForm
              key="extension"
              merchant={merchant}
              extending
              days={1}
              close={close}
              onSaved={() => updated()}
            />
          ) : (
            <QuerySection query={pricing}>
              {(settings) => (
                <TrialForm
                  key="trial"
                  merchant={merchant}
                  extending={false}
                  days={settings.default_trial_days}
                  close={close}
                  onSaved={() => updated()}
                />
              )}
            </QuerySection>
          )
        ) : (
          <PaidForm
            key={action.type === 'upgrade' ? action.period.id : 'purchase'}
            merchant={merchant}
            today={workspace.business_date}
            action={action}
            close={close}
            onSaved={updated}
          />
        ))}
      <section className="account-card grid gap-3">
        <h2 className="text-xl font-bold">{t('billing.currentPeriod')}</h2>
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div>
            <dt className="text-sm text-muted-foreground">{t('billing.effectiveStatus')}</dt>
            <dd>{t(`billing.status.${workspace.status}`)}</dd>
          </div>
          {identity && (
            <div>
              <dt className="text-sm text-muted-foreground">{t('billing.administration')}</dt>
              <dd>{t(identity.is_active ? 'billing.enabled' : 'billing.disabled')}</dd>
            </div>
          )}
          <div>
            <dt className="text-sm text-muted-foreground">{t('billing.expires')}</dt>
            <dd>{date(workspace.period?.expires_at, language, true)}</dd>
          </div>
          {period && (
            <div>
              <dt className="text-sm text-muted-foreground">{t('billing.planLabel')}</dt>
              <dd>{t(`billing.plan.${period.subscription_type}`)}</dd>
            </div>
          )}
          {period && (
            <div>
              <dt className="text-sm text-muted-foreground">{t('billing.starts')}</dt>
              <dd>{date(period.starts_at, language, true)}</dd>
            </div>
          )}
          {period && (
            <div>
              <dt className="text-sm text-muted-foreground">{t('billing.branches')}</dt>
              <dd>{t('billing.branchCount', { count: period.branch_count })}</dd>
            </div>
          )}
          {period && (
            <div>
              <dt className="text-sm text-muted-foreground">{t('billing.finalPrice')}</dt>
              <dd>
                <bdi>{money(period.final_price, language)}</bdi>
              </dd>
            </div>
          )}
        </dl>
        {period &&
          workspace.coverage_ends_at &&
          period.expires_at !== workspace.coverage_ends_at && (
            <p className="text-sm">
              {t('billing.prepaidUntil', {
                date: date(workspace.coverage_ends_at, language, true),
              })}
            </p>
          )}
        {branch.data && (
          <p role="status" className="text-sm">
            {t('billing.branchCreatedUncovered')}
          </p>
        )}
        {branch.error && (
          <p role="status" className="text-sm">
            {t('billing.branchLookupFailed')}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button
            disabled={Boolean(action)}
            onClick={() => {
              setResult(undefined)
              setAction({ type: 'purchase', paymentType: workspace.purchase_type })
            }}
          >
            {t(workspace.purchase_type === 'RENEWAL' ? 'billing.renew' : 'billing.activate')}
          </Button>
          {workspace.trial_allowed && (
            <Button
              disabled={Boolean(action)}
              variant="outline"
              onClick={() => setAction({ type: 'trial' })}
            >
              {t('billing.grantTrial')}
            </Button>
          )}
          {workspace.extension_allowed && (
            <Button
              disabled={Boolean(action)}
              variant="outline"
              onClick={() => setAction({ type: 'extension' })}
            >
              {t('billing.extendTrial')}
            </Button>
          )}
          {period && period.subscription_type !== 'TRIAL' && (
            <Button disabled={Boolean(action)} variant="outline" onClick={() => upgrade(period)}>
              {t('billing.upgrade')}
            </Button>
          )}
        </div>
        <BranchCoverage key={period?.id ?? 'uncovered'} merchant={merchant} period={period?.id} />
      </section>
      <section className="account-card grid gap-3">
        <h2 className="text-xl font-bold">{t('billing.prepaidPeriods')}</h2>
        <QuerySection query={future}>
          {(periods) => (
            <>
              {!periods.items.length && (
                <p className="text-sm text-muted-foreground">{t('billing.noPrepaid')}</p>
              )}
              {periods.items.map((item) => (
                <div
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2"
                >
                  <div>
                    <p className="font-semibold">{t(`billing.plan.${item.subscription_type}`)}</p>
                    <p className="text-sm text-muted-foreground">
                      <bdi>
                        {date(item.starts_at, language)} – {date(item.expires_at, language)}
                      </bdi>
                      {' · '}
                      {t('billing.branchCount', { count: item.branch_count })}
                    </p>
                  </div>
                  {item.subscription_type !== 'TRIAL' && (
                    <Button
                      disabled={Boolean(action)}
                      variant="outline"
                      onClick={() => upgrade(item)}
                    >
                      {t('billing.upgradePrepaid')}
                    </Button>
                  )}
                </div>
              ))}
              {periods.total_pages > 1 && (
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" disabled={page === 1} onClick={() => setPage(page - 1)}>
                    {t('billing.previous')}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={page >= periods.total_pages}
                    onClick={() => setPage(page + 1)}
                  >
                    {t('billing.next')}
                  </Button>
                </div>
              )}
            </>
          )}
        </QuerySection>
      </section>
    </div>
  )
}

const historySorts = ['starts_at', 'expires_at', 'created_at'] as const
export function SubscriptionHistory() {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const { merchantId = '' } = useParams()
  const api = useBillingApi()
  const state = useListControls(historySorts, 'starts_at')
  const plan = choice(state.params, 'subscription_type', plans)
  const filters = {
    ...queryPage(state),
    ...readDates(state.params),
    merchant_id: merchantId,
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
