import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { FilterBar, ListSelect } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { validEntityId } from '@/features/auth/contracts'
import { translatedField } from '@/features/merchants/data-format'
import { PageHeader } from '@/features/merchants/presentation'
import { TenantFilters } from '@/features/merchants/tenant-filters'
import { usePreferences } from '@/features/preferences/context'
import { useBillingApi } from '@/features/subscriptions/api'
import { date } from '@/features/subscriptions/format'
import { choice, queryPage, readDates } from '@/features/subscriptions/list-state'
import {
  BillingTable,
  DateFilter,
  ListCriteria,
  Metrics,
  QuerySection,
} from '@/features/subscriptions/list-ui'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { formatInteger } from '@/lib/format'

type Campaign = components['schemas']['CampaignRecord']
type Detail = components['schemas']['CampaignInfo']
type Summary = components['schemas']['CampaignSummary']
type Proximity = components['schemas']['ProximityRow']
const sorts = ['created_at', 'scheduled_at', 'title'] as const
const scopes = ['ALL_CUSTOMERS', 'BY_BRANCH', 'SELECTED_CUSTOMERS'] as const
const states = ['DRAFT', 'SCHEDULED', 'SENDING', 'COMPLETED', 'FAILED', 'CANCELLED'] as const
const providers = ['APPLE', 'GOOGLE'] as const
const root = '/admin/marketing'

export function Component() {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const state = useListControls(sorts, 'created_at')
  const api = useBillingApi()
  const keys = [...api.summary, 'marketing']
  const proximity = state.params.get('view') === 'proximity'
  const selectId = (key: string) => {
    const value = state.params.get(key) ?? undefined
    return validEntityId(value) ? value : undefined
  }
  const merchant = selectId('merchant_id')
  const branch = selectId('branch_id')
  const campaign = selectId('campaign_id')
  const provider = choice(state.params, 'provider', providers)
  const status = choice(state.params, 'status', states)
  const target_type = choice(state.params, 'target_type', scopes)
  const scope = {
    merchant_id: merchant,
    branch_id: branch,
    search: state.search || undefined,
    sort_language: language,
  }
  const filters = { ...scope, provider, status, target_type, ...readDates(state.params) }
  const placement = {
    ...scope,
    page: state.pagination.pageIndex + 1,
    page_size: state.pagination.pageSize,
  }
  const summary = useQuery<Summary, ApiError>({
    queryKey: [...keys, 'summary', filters],
    enabled: !proximity,
    queryFn: ({ signal }) => api.request(`${root}/summary`, { params: filters, signal }),
  })
  const rows = useQuery<PageResult<Campaign>, ApiError>({
    queryKey: [...keys, 'campaigns', filters, queryPage(state)],
    enabled: !proximity,
    queryFn: ({ signal }) =>
      api.request(`${root}/campaigns`, { params: { ...queryPage(state), ...filters }, signal }),
    placeholderData: keepPreviousData,
  })
  const detail = useQuery<Detail, ApiError>({
    queryKey: [...keys, 'campaign', campaign],
    enabled: !proximity && Boolean(campaign),
    queryFn: ({ signal }) => api.request(`${root}/campaigns/${campaign}`, { signal }),
  })
  const locations = useQuery<PageResult<Proximity>, ApiError>({
    queryKey: [...keys, 'proximity', placement],
    enabled: proximity,
    queryFn: ({ signal }) => api.request(`${root}/proximity`, { params: placement, signal }),
    placeholderData: keepPreviousData,
  })
  const filtered = Boolean(
    state.search ||
    merchant ||
    branch ||
    (!proximity && (status || provider || target_type || filters.date_from)),
  )
  const merchantColumn = <Row extends Campaign | Proximity>(): DataColumn<Row> => ({
    id: 'merchant',
    header: t('billing.merchant'),
    cell: ({ row: { original: item } }) => (
      <bdi>
        {translatedField(
          item.merchant_name,
          item.merchant_name_ar,
          item.merchant_name_en,
          language,
        ) ?? item.merchant_name}
      </bdi>
    ),
  })
  const campaignColumns: DataColumn<Campaign>[] = [
    merchantColumn<Campaign>(),
    {
      id: 'title',
      header: t('monitor.campaigns'),
      cell: ({ row: { original } }) => (
        <Button
          variant="ghost"
          className="justify-start text-link"
          onClick={() => state.setCriterion('campaign_id', original.id)}
        >
          <bdi>
            {translatedField(original.title, original.title_ar, original.title_en, language) ??
              original.title}
          </bdi>
        </Button>
      ),
    },
    {
      id: 'scope',
      header: t('monitor.audience'),
      cell: ({ row: { original } }) => (
        <>
          {t(`monitor.${original.target_type}`)}
          {original.branch_name && (
            <p>
              <bdi>{original.branch_name}</bdi>
            </p>
          )}
        </>
      ),
    },
    {
      id: 'state',
      header: t('monitor.state'),
      cell: ({ row }) => t(`monitor.${row.original.status}`),
    },
    {
      id: 'schedule',
      header: t('monitor.scheduled'),
      cell: ({ row }) => date(row.original.scheduled_at, language, true),
    },
    {
      id: 'count',
      header: t('monitor.recipients'),
      cell: ({ row }) => formatInteger(row.original.recipients, language),
    },
    {
      id: 'accepted',
      header: t('monitor.ACCEPTED'),
      cell: ({ row }) => formatInteger(row.original.accepted, language),
    },
  ]
  const proximityColumns: DataColumn<Proximity>[] = [
    merchantColumn<Proximity>(),
    {
      id: 'branch',
      header: t('billing.branch'),
      cell: ({ row: { original } }) => (
        <bdi>
          {translatedField(original.name, original.name_ar, original.name_en, language) ??
            original.name}
        </bdi>
      ),
    },
    {
      id: 'coverage',
      header: t('billing.coverage'),
      cell: ({ row }) => t(row.original.has_coverage ? 'billing.covered' : 'billing.uncovered'),
    },
    {
      id: 'radius',
      header: t('monitor.radius'),
      cell: ({ row }) =>
        row.original.requested_radius === null
          ? '—'
          : formatInteger(row.original.requested_radius, language),
    },
    {
      id: 'hours',
      header: t('monitor.hours'),
      cell: ({ row }) =>
        t(
          row.original.open_now === null
            ? 'monitor.UNKNOWN'
            : row.original.open_now
              ? 'monitor.open'
              : 'monitor.closed',
        ),
    },
    {
      id: 'providers',
      header: t('monitor.provider'),
      cell: ({ row }) =>
        [
          row.original.apple_available && t('monitor.APPLE'),
          row.original.google_available && t('monitor.GOOGLE'),
        ]
          .filter(Boolean)
          .join(' · ') || t('monitor.UNAVAILABLE'),
    },
  ]

  return (
    <div className="grid gap-3">
      <PageHeader title={t('workspace.marketing')} />
      <div className="flex flex-wrap gap-2">
        <Button
          variant={proximity ? 'outline' : 'primary'}
          aria-pressed={!proximity}
          onClick={() => state.setCriterion('view', '')}
        >
          {t('monitor.campaigns')}
        </Button>
        <Button
          variant={proximity ? 'primary' : 'outline'}
          aria-pressed={proximity}
          onClick={() => state.setCriteria({ view: 'proximity', campaign_id: '' })}
        >
          {t('monitor.proximity')}
        </Button>
      </div>
      {proximity ? (
        <p className="text-sm text-muted-foreground">{t('monitor.proximityHelp')}</p>
      ) : (
        <QuerySection query={summary}>
          {(metrics) => (
            <>
              <Metrics
                values={states.map((key) => [
                  t(`monitor.${key}`),
                  formatInteger(metrics.states[key] ?? 0, language),
                ])}
              />
              <p className="text-sm text-muted-foreground">{t('monitor.messagingBlocked')}</p>
              {metrics.google_blocker === 'GOOGLE_PROMOTIONS_DISABLED' && (
                <p className="text-sm text-muted-foreground">{t('monitor.promotionsDisabled')}</p>
              )}
              {metrics.merchant_daily_limit != null && (
                <p className="text-sm">
                  {t('monitor.dailyLimit', {
                    remaining: metrics.remaining_today,
                    limit: metrics.merchant_daily_limit,
                  })}
                </p>
              )}
            </>
          )}
        </QuerySection>
      )}
      {!proximity && campaign && (
        <section className="workspace-panel grid gap-3" aria-label={t('monitor.campaignDetails')}>
          <div>
            <Button variant="ghost" onClick={() => state.setCriterion('campaign_id', '')}>
              {t('actions.close')}
            </Button>
          </div>
          <QuerySection query={detail}>
            {(item) => (
              <>
                <h2 className="font-bold">
                  <bdi>
                    {translatedField(item.title, item.title_ar, item.title_en, language) ??
                      item.title}
                  </bdi>
                </h2>
                {item.message_ar && (
                  <p lang="ar" dir="rtl" className="whitespace-pre-wrap wrap-anywhere">
                    {item.message_ar}
                  </p>
                )}
                {item.message_en && (
                  <p lang="en" dir="ltr" className="whitespace-pre-wrap wrap-anywhere">
                    {item.message_en}
                  </p>
                )}
                {!item.message_ar && !item.message_en && <p dir="auto">{item.message}</p>}
                <Metrics
                  values={[
                    [t('monitor.scheduled'), date(item.scheduled_at, language, true)],
                    [t('billing.starts'), date(item.started_at, language, true)],
                    [t('monitor.COMPLETED'), date(item.completed_at, language, true)],
                    [t('monitor.ACCEPTED'), formatInteger(item.accepted, language)],
                    [t('monitor.FAILED'), formatInteger(item.failed, language)],
                    [t('monitor.SKIPPED'), formatInteger(item.skipped, language)],
                  ]}
                />
                {(item.error || Object.keys(item.failure_counts).length > 0) && (
                  <ul className="text-sm text-muted-foreground">
                    {item.error && (
                      <li>
                        {t(`monitor.errors.${item.error}`, {
                          defaultValue: t('monitor.failedCampaign'),
                        })}
                      </li>
                    )}
                    {Object.entries(item.failure_counts).map(([reason, count]) => (
                      <li key={reason}>
                        {t(`monitor.errors.${reason}`, {
                          defaultValue: t('monitor.failedCampaign'),
                        })}{' '}
                        · {formatInteger(count, language)}
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </QuerySection>
        </section>
      )}
      <section className="workspace-panel">
        <FilterBar>
          <ListCriteria controls={state} sorts={proximity ? [] : sorts} />
          <details>
            <summary className="cursor-pointer p-2 font-semibold">
              {t('billing.advancedFilters')}
            </summary>
            <div className="flex flex-wrap items-end gap-2 p-2">
              <TenantFilters
                merchant={merchant}
                branch={branch}
                onMerchant={(value) => state.setCriteria({ merchant_id: value, branch_id: '' })}
                onBranch={(value) => state.setCriterion('branch_id', value)}
              />
              {!proximity && (
                <>
                  <ListSelect
                    label={t('monitor.state')}
                    value={status ?? ''}
                    onChange={(value) => state.setCriterion('status', value)}
                    options={[
                      ['', t('billing.all')],
                      ...states.map((value): [string, string] => [value, t(`monitor.${value}`)]),
                    ]}
                  />
                  <ListSelect
                    label={t('monitor.audience')}
                    value={target_type ?? ''}
                    onChange={(value) => state.setCriterion('target_type', value)}
                    options={[
                      ['', t('billing.all')],
                      ...scopes.map((value): [string, string] => [value, t(`monitor.${value}`)]),
                    ]}
                  />
                  <ListSelect
                    label={t('monitor.provider')}
                    value={provider ?? ''}
                    onChange={(value) => state.setCriterion('provider', value)}
                    options={[
                      ['', t('billing.all')],
                      ...providers.map((value): [string, string] => [value, t(`monitor.${value}`)]),
                    ]}
                  />
                  <DateFilter controls={state} />
                </>
              )}
            </div>
          </details>
          {filtered && (
            <Button variant="ghost" onClick={state.reset}>
              {t('manage.resetFilters')}
            </Button>
          )}
        </FilterBar>
        {proximity ? (
          <BillingTable
            query={locations}
            state={state}
            filtered={filtered}
            columns={proximityColumns}
            label={t('monitor.proximity')}
          />
        ) : (
          <BillingTable
            query={rows}
            state={state}
            filtered={filtered}
            columns={campaignColumns}
            label={t('monitor.campaigns')}
          />
        )}
      </section>
    </div>
  )
}
