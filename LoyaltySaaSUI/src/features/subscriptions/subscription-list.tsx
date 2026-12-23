import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { DataColumn } from '@/components/shared/data-table'
import { FilterBar, ListSelect } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { translatedField } from '@/features/merchants/data-format'
import { PageHeader, StatusBadge } from '@/features/merchants/presentation'
import { usePreferences } from '@/features/preferences/context'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import { formatInteger } from '@/lib/format'
import {
  base,
  billingPath,
  merchantBillingPath,
  type PageResult,
  type SubscriptionRow,
  type SubscriptionSummary,
  useBillingApi,
} from './api'
import { date, money, whatsappLink } from './format'
import { BillingTable, DateFilter, ListCriteria, Metrics, QuerySection } from './list-ui'
import { choice, plans, queryPage, readDates, statuses, thresholds } from './list-state'

const sorts = ['coverage_ends_at', 'name'] as const
type Row = SubscriptionRow & { id: string }

export function Component() {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useBillingApi()
  const state = useListControls(sorts, 'coverage_ends_at', 'asc')
  const status = choice(state.params, 'status', statuses)
  const plan = choice(state.params, 'subscription_type', plans)
  const upcoming = choice(state.params, 'remaining_days_max', thresholds)
  const { date_from, date_to } = readDates(state.params)
  const params = {
    ...queryPage(state),
    status,
    subscription_type: plan,
    remaining_days_max: upcoming,
    sort_language: state.sort === 'name' ? language : undefined,
    date_from,
    date_to,
    is_active: state.active,
  }
  const query = useQuery<PageResult<Row>, ApiError>({
    queryKey: [...api.statusLists, params],
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) => {
      const result = await api.request<PageResult<SubscriptionRow>>(`${base}/merchants`, {
        params,
        signal,
      })
      return {
        ...result,
        items: result.items.map((entry) => ({ ...entry, id: entry.merchant_id })),
      }
    },
  })
  const summary = useQuery<SubscriptionSummary, ApiError>({
    queryKey: api.summary,
    queryFn: ({ signal }) => api.request(`${base}/summary`, { signal }),
  })
  const filtered = state.filtered || Boolean(status || plan || upcoming || date_from)
  const columns: DataColumn<Row>[] = [
    {
      id: 'name',
      header: t('billing.merchant'),
      cell: ({ row: { original } }) => {
        const name =
          translatedField(original.name, original.name_ar, original.name_en, language) ??
          original.name
        return (
          <div className="grid gap-1">
            <Link
              className="font-semibold text-primary underline-offset-4 hover:underline"
              to={merchantBillingPath(original.id)}
            >
              <bdi>{name}</bdi>
            </Link>
            <span>
              <StatusBadge active={original.is_active} />
            </span>
          </div>
        )
      },
    },
    {
      id: 'plan',
      header: t('billing.planLabel'),
      cell: ({ row: { original } }) => (
        <div>
          <span>
            {original.subscription_type ? t(`billing.plan.${original.subscription_type}`) : '—'}
          </span>
          <p className="text-xs text-muted-foreground">
            {t('billing.branchCount', { count: original.branch_count })}
          </p>
        </div>
      ),
    },
    {
      id: 'amount',
      header: t('billing.finalPrice'),
      cell: ({ row: { original } }) => (
        <div>
          <bdi>{money(original.final_price, language)}</bdi>
          {original.original_price != null && (
            <p className="text-xs text-muted-foreground">
              {t('billing.originalPrice')} <bdi>{money(original.original_price, language)}</bdi>
            </p>
          )}
        </div>
      ),
    },
    {
      id: 'coverage_ends_at',
      header: t('billing.coverage'),
      cell: ({ row: { original } }) => (
        <div className="text-sm">
          <bdi>
            {date(original.starts_at, language)} – {date(original.expires_at, language)}
          </bdi>
          {original.coverage_ends_at && original.coverage_ends_at !== original.expires_at && (
            <p className="text-xs text-muted-foreground">
              {t('billing.prepaidUntil', { date: date(original.coverage_ends_at, language) })}
            </p>
          )}
        </div>
      ),
    },
    {
      id: 'status',
      header: t('billing.effectiveStatus'),
      cell: ({ row: { original } }) => (
        <div className="grid gap-1">
          <span
            className={original.status === 'EXPIRED' ? 'font-bold text-danger' : 'font-semibold'}
          >
            {t(`billing.status.${original.status}`)}
          </span>
          {original.remaining_days != null && original.status !== 'EXPIRED' && (
            <span className="text-xs text-muted-foreground">
              {t('billing.remaining', { count: original.remaining_days })}
            </span>
          )}
        </div>
      ),
    },
    {
      id: 'actions',
      header: t('manage.actions'),
      cell: ({ row: { original } }) => {
        const expires = date(original.coverage_ends_at, language)
        const isExpired = original.status === 'EXPIRED'
        const remind =
          isExpired || (original.remaining_days != null && original.remaining_days <= 30)
        const name =
          translatedField(original.name, original.name_ar, original.name_en, language) ??
          original.name
        const contact = remind
          ? whatsappLink(
              original.whatsapp_phone,
              t(isExpired ? 'billing.whatsappExpired' : 'billing.whatsappUpcoming', {
                name,
                expires,
              }),
            )
          : undefined
        return (
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" asChild>
              <Link to={`${merchantBillingPath(original.id)}?action=purchase`}>
                {t(original.status === 'INACTIVE' ? 'billing.activate' : 'billing.reviewPurchase')}
              </Link>
            </Button>
            {remind &&
              (contact ? (
                <Button variant="ghost" asChild>
                  <a href={contact} target="_blank" rel="noreferrer noopener">
                    {t('billing.whatsapp')}
                  </a>
                </Button>
              ) : (
                <span className="text-xs text-muted-foreground">{t('billing.noContact')}</span>
              ))}
          </div>
        )
      },
    },
  ]
  function reminder(value: string) {
    state.setCriteria({
      remaining_days_max: value === 'expired' ? '' : value,
      status: value === 'expired' ? 'EXPIRED' : '',
      sort_by: 'coverage_ends_at',
      sort_direction: 'asc',
      date_from: '',
      date_to: '',
    })
  }
  return (
    <div className="grid gap-4">
      <PageHeader
        title={t('workspace.subscriptions')}
        description={t('billing.subscriptionHelp')}
        action={
          <Button asChild>
            <Link to={`${billingPath}/pricing`}>{t('billing.priceTitle')}</Link>
          </Button>
        }
      />
      <QuerySection query={summary}>
        {(counts) => (
          <Metrics
            values={[
              [t('billing.status.ACTIVE'), formatInteger(counts.active, language)],
              [t('billing.status.TRIAL'), formatInteger(counts.trial, language)],
              [t('billing.upcoming'), formatInteger(counts.upcoming['30'] ?? 0, language)],
              [t('billing.status.EXPIRED'), formatInteger(counts.expired, language)],
              [t('billing.status.INACTIVE'), formatInteger(counts.inactive, language)],
              [
                t('billing.adminInactive'),
                formatInteger(counts.administratively_disabled, language),
              ],
            ]}
          />
        )}
      </QuerySection>
      <section className="account-card grid gap-2">
        <h2 className="text-lg font-bold">{t('billing.reminders')}</h2>
        <p className="text-sm text-muted-foreground">{t('billing.reminderHelp')}</p>
        <div className="flex flex-wrap gap-2">
          {['expired', ...thresholds].map((key) => (
            <Button
              key={key}
              variant="outline"
              aria-pressed={key === 'expired' ? status === 'EXPIRED' : upcoming === key}
              onClick={() => reminder(key)}
            >
              {key === 'expired'
                ? t('billing.status.EXPIRED')
                : t('billing.within', { days: formatInteger(key, language) })}
              {summary.data && (
                <bdi>
                  {formatInteger(
                    key === 'expired' ? summary.data.expired : (summary.data.upcoming[key] ?? 0),
                    language,
                  )}
                </bdi>
              )}
            </Button>
          ))}
        </div>
      </section>
      <section className="account-card min-w-0">
        <FilterBar>
          <ListCriteria controls={state} sorts={sorts} />
          <ListSelect
            label={t('billing.effectiveStatus')}
            value={status ?? ''}
            options={[
              ['', t('billing.all')],
              ...statuses.map((item): [string, string] => [item, t(`billing.status.${item}`)]),
            ]}
            onChange={(value) => state.setCriteria({ status: value, remaining_days_max: '' })}
          />
          <ListSelect
            label={t('billing.planLabel')}
            value={plan ?? ''}
            options={[
              ['', t('billing.all')],
              ...plans.map((item): [string, string] => [item, t(`billing.plan.${item}`)]),
            ]}
            onChange={(value) => state.setCriterion('subscription_type', value)}
          />
          <ListSelect
            label={t('billing.administration')}
            value={state.active === undefined ? '' : String(state.active)}
            options={[
              ['', t('billing.all')],
              ['true', t('billing.enabled')],
              ['false', t('billing.disabled')],
            ]}
            onChange={(value) => state.setCriterion('is_active', value)}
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
          label={t('workspace.subscriptions')}
        />
      </section>
    </div>
  )
}
