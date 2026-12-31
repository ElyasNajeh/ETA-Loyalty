import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { ListSelect, SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import {
  hasCoverage,
  useOwnerApi,
  useOwnerBranch,
  useOwnerEntitlement,
  type Schema,
} from '@/features/merchant-workspace/api'
import { InvalidBranch } from '@/features/merchant-workspace/presentation'
import { WorkspaceTabs } from '@/features/merchant-workspace/workspace-tabs'
import { choice, queryPage, readDates } from '@/features/subscriptions/list-state'
import { BillingTable, DateFilter, QuerySection } from '@/features/subscriptions/list-ui'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import { formatDate, formatInteger } from '@/lib/format'
import {
  campaignStatuses,
  campaignTitle,
  campaignBranchNames,
  notificationStatuses,
  useMarketingReport,
  type Campaign,
} from './api'
import { BirthdayRecurring, BirthdaySettings } from './birthday'
import { MarketingMetrics, NotificationSettings, ProviderPolicy } from './summary'

const tabs = ['overview', 'campaigns', 'notifications', 'birthday', 'reactivation'] as const
const sorts = ['created_at', 'scheduled_at', 'title'] as const
const notificationSort = ['updated_at'] as const

export function Component() {
  const { t } = useTranslation()
  const branch = useOwnerBranch()
  const coverage = useOwnerEntitlement()
  if (branch.invalid) return <InvalidBranch />
  return (
    <div className="grid min-w-0 gap-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">{t('workspace.marketing')}</h1>
        {hasCoverage(coverage.data?.status) && (
          <Button asChild>
            <Link to={branch.link('/merchant/marketing/new')}>{t('marketingOwner.create')}</Link>
          </Button>
        )}
      </header>
      <WorkspaceTabs
        items={tabs}
        initial="overview"
        label="workspace.marketing"
        tabLabel={(item) => t(`marketingOwner.tab.${item}`)}
      >
        {(item) =>
          item === 'campaigns' ? (
            <Campaigns key={branch.selected} />
          ) : item === 'notifications' ? (
            <Notifications key={branch.selected} />
          ) : item === 'birthday' || item === 'reactivation' ? (
            <BirthdaySettings kind={item} />
          ) : (
            <Overview key={branch.selected} />
          )
        }
      </WorkspaceTabs>
    </div>
  )
}

function Overview() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const report = useMarketingReport(branch.branchId)
  const campaigns = useQuery<PageResult<Campaign>, ApiError>({
    queryKey: [...api.key, 'marketing', 'recent', branch.branchId],
    queryFn: ({ signal }) =>
      api.request('/my/marketing/campaigns', {
        signal,
        params: {
          branch_id: branch.branchId,
          page_size: 5,
          sort_direction: 'desc',
        },
      }),
  })
  return (
    <>
      <QuerySection query={report}>
        {(data) => (
          <>
            <MarketingMetrics data={data} />
            <div className="flex flex-wrap gap-3">
              {campaignStatuses.map((status) => (
                <span key={status} className="rounded-md bg-muted px-2 py-1 text-sm">
                  {t(`marketingOwner.status.${status}`)} ·{' '}
                  {formatInteger(data.statuses[status] ?? 0, api.language)}
                </span>
              ))}
            </div>
          </>
        )}
      </QuerySection>
      <ProviderPolicy />
      <section className="workspace-panel grid gap-3">
        <h2 className="font-semibold">{t('marketingOwner.recent')}</h2>
        <QuerySection query={campaigns}>
          {({ items }) =>
            items.length ? (
              <ul className="divide-y divide-border">
                {items.map((item) => (
                  <li
                    key={item.id}
                    className="flex flex-wrap items-center justify-between gap-2 py-2"
                  >
                    <div>
                      <Link
                        className="text-link underline"
                        to={branch.link(`/merchant/marketing/${item.id}`)}
                      >
                        <bdi>{campaignTitle(item, api.language)}</bdi>
                      </Link>
                      <span className="block text-xs text-muted-foreground">
                        {t(`marketingOwner.source.${item.source ?? 'MANUAL'}`)}
                      </span>
                    </div>
                    <span>{t(`marketingOwner.status.${item.status}`)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p>{t('billing.noRecords')}</p>
            )
          }
        </QuerySection>
      </section>
    </>
  )
}

function Campaigns() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const controls = useListControls(sorts, 'created_at', 'desc')
  const status = choice(controls.params, 'status', campaignStatuses)
  const cards = controls.params.get('view') === 'cards'
  const params = {
    ...queryPage(controls),
    ...readDates(controls.params),
    status,
    sort_language: api.language,
    branch_id: branch.branchId,
  }
  const query = useQuery<PageResult<Campaign>, ApiError>({
    queryKey: [...api.key, 'marketing', 'campaigns', params],
    queryFn: ({ signal }) => api.request('/my/marketing/campaigns', { signal, params }),
    placeholderData: keepPreviousData,
  })
  const branches = (data: Campaign) =>
    campaignBranchNames(data, api.language).join(' · ') ||
    t(
      data.target_type === 'SELECTED_CUSTOMERS'
        ? 'marketingOwner.target.SELECTED_CUSTOMERS'
        : 'workspace.allBranches',
    )
  const label = (data: Campaign) => t(`marketingOwner.status.${data.status}`)
  const open = (item: Campaign) => (
    <Link
      className="text-link underline"
      to={{ pathname: `/merchant/marketing/${item.id}`, search: controls.params.toString() }}
    >
      {t('owner.details')}
    </Link>
  )
  const columns: DataColumn<Campaign>[] = [
    {
      accessorKey: 'title',
      header: t('marketingOwner.name'),
      cell: ({ row }) => (
        <div className="grid gap-1">
          <bdi>{campaignTitle(row.original, api.language)}</bdi>
          <span className="text-xs text-muted-foreground">
            {t(`marketingOwner.source.${row.original.source ?? 'MANUAL'}`)}
          </span>
        </div>
      ),
    },
    {
      accessorKey: 'status',
      header: t('marketingOwner.statusLabel'),
      cell: ({ row }) => label(row.original),
    },
    {
      accessorKey: 'targeted_customers',
      header: t('marketingOwner.targeted'),
      cell: ({ row }) => formatInteger(row.original.targeted_customers ?? 0, api.language),
    },
    {
      accessorKey: 'created_at',
      header: t('owner.created'),
      cell: ({ row }) => formatDate(row.original.created_at, api.language),
    },
    {
      id: 'branches',
      header: t('marketingOwner.branches'),
      cell: ({ row }) => <bdi>{branches(row.original)}</bdi>,
    },
    { id: 'open', header: t('owner.actions'), cell: ({ row }) => open(row.original) },
  ]
  return (
    <section className="workspace-panel grid min-w-0 gap-3">
      <BirthdayRecurring />
      <div className="flex flex-wrap items-end gap-3">
        <SearchInput
          value={controls.search}
          label={t('marketingOwner.search')}
          onChange={(value) => controls.setCriterion('search', value, true)}
        />
        <ListSelect
          label={t('marketingOwner.statusLabel')}
          value={status ?? ''}
          options={[
            ['', t('owner.allStatuses')],
            ...campaignStatuses.map((value): [string, string] => [
              value,
              t(`marketingOwner.status.${value}`),
            ]),
          ]}
          onChange={(value) => controls.setCriterion('status', value)}
        />
        <ListSelect
          label={t('manage.sortBy')}
          value={controls.sort}
          options={sorts.map((sort) => [sort, t(`marketingOwner.sort.${sort}`)])}
          onChange={(value) => controls.setCriterion('sort_by', value)}
        />
        <ListSelect
          label={t('billing.direction')}
          value={controls.direction}
          options={[
            ['asc', t('billing.asc')],
            ['desc', t('billing.desc')],
          ]}
          onChange={(value) => controls.setCriterion('sort_direction', value)}
        />
        <DateFilter controls={controls} />
        <div className="flex gap-2">
          <Button
            variant="outline"
            aria-pressed={!cards}
            onClick={() => controls.setCriterion('view', '')}
          >
            {t('owner.rewardTable')}
          </Button>
          <Button
            variant="outline"
            aria-pressed={cards}
            onClick={() => controls.setCriterion('view', 'cards')}
          >
            {t('owner.rewardCards')}
          </Button>
        </div>
      </div>
      <BillingTable
        query={query}
        columns={columns}
        state={controls}
        label={t('marketingOwner.tab.campaigns')}
        filtered={Boolean(controls.search || status || branch.branchId || params.date_from)}
        renderCard={
          cards
            ? (item) => (
                <article className="grid min-w-0 gap-2">
                  <h2 className="font-semibold wrap-anywhere" dir="auto">
                    {campaignTitle(item, api.language)}
                  </h2>
                  <p>
                    {label(item)} · {formatDate(item.created_at, api.language)}
                  </p>
                  <p>
                    {t('marketingOwner.targeted')}{' '}
                    <bdi>{formatInteger(item.targeted_customers ?? 0, api.language)}</bdi>
                  </p>
                  <p>
                    <bdi>{branches(item)}</bdi> ·{' '}
                    {t(`marketingOwner.provider.${item.delivery_provider ?? 'GOOGLE'}`)}
                  </p>
                  {open(item)}
                </article>
              )
            : undefined
        }
      />
    </section>
  )
}

export function Notifications({ campaignId }: { campaignId?: string }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const controls = useListControls(notificationSort, 'updated_at', 'desc')
  const status = choice(controls.params, 'notification_status', notificationStatuses)
  const provider = choice(controls.params, 'notification_provider', ['GOOGLE', 'APPLE'] as const)
  const { search, page, page_size, sort_direction } = queryPage(controls)
  const dates = readDates(controls.params)
  const params = {
    search,
    page,
    page_size,
    sort_direction,
    ...dates,
    status,
    provider,
    campaign_id: campaignId,
    branch_id: branch.branchId,
  }
  type Row = Schema['NotificationRow'] & { id: string }
  const query = useQuery<PageResult<Schema['NotificationRow']>, ApiError, PageResult<Row>>({
    queryKey: [...api.key, 'marketing', 'notifications', params],
    queryFn: ({ signal }) => api.request('/my/marketing/notifications', { signal, params }),
    placeholderData: keepPreviousData,
    select: (data) => ({
      ...data,
      items: data.items.map((item) => ({
        ...item,
        id: `${item.campaign_id}:${item.customer_id}:${item.provider ?? 'GOOGLE'}`,
      })),
    }),
  })
  const report = useMarketingReport(branch.branchId)
  const columns: DataColumn<Row>[] = [
    {
      id: 'provider',
      header: t('marketingOwner.deliveryProvider'),
      cell: ({ row }) => t(`marketingOwner.provider.${row.original.provider ?? 'GOOGLE'}`),
    },
    {
      id: 'campaign',
      header: t('marketingOwner.name'),
      cell: ({ row }) => <bdi>{campaignTitle(row.original, api.language)}</bdi>,
    },
    {
      accessorKey: 'status',
      header: t('marketingOwner.statusLabel'),
      cell: ({ row }) => (
        <div>
          {row.original.status === 'PENDING' && row.original.reason
            ? t('marketingOwner.retryQueued')
            : row.original.reason === 'GOOGLE_OUTCOME_UNKNOWN'
              ? t('marketingOwner.unconfirmed')
              : t(`marketingOwner.delivery.${row.original.status}`)}
          {row.original.reason && (
            <p className="text-xs text-muted-foreground">
              {t(`marketingOwner.reason.${row.original.reason}`, {
                defaultValue: t('marketingOwner.reasonUnavailable'),
              })}
            </p>
          )}
        </div>
      ),
    },
    {
      accessorKey: 'attempt_count',
      header: t('marketingOwner.attempts'),
      cell: ({ row }) =>
        row.original.provider === 'APPLE' ? (
          <span
            aria-label={t('marketingOwner.attemptsUnavailable')}
            title={t('marketingOwner.attemptsUnavailable')}
            role="img"
          >
            —
          </span>
        ) : (
          formatInteger(row.original.attempt_count, api.language)
        ),
    },
    {
      accessorKey: 'updated_at',
      header: t('marketingOwner.updated'),
      cell: ({ row }) => formatDate(row.original.updated_at, api.language, true),
    },
  ]
  return (
    <>
      {!campaignId && (
        <>
          <QuerySection query={report}>{(data) => <MarketingMetrics data={data} />}</QuerySection>
          <NotificationSettings />
          <Button variant="outline" asChild className="justify-self-start">
            <Link to={branch.link('/merchant/card')}>{t('marketingOwner.viewWalletUpdates')}</Link>
          </Button>
        </>
      )}
      <section className="workspace-panel grid min-w-0 gap-3">
        <h2 className="font-semibold">{t('marketingOwner.history')}</h2>
        <p className="text-sm text-muted-foreground">{t('marketingOwner.deliveryNote')}</p>
        <div className="flex flex-wrap items-end gap-3">
          <SearchInput
            label={t('marketingOwner.search')}
            value={controls.search}
            onChange={(value) => controls.setCriterion('search', value, true)}
          />
          <ListSelect
            label={t('marketingOwner.statusLabel')}
            value={status ?? ''}
            options={[
              ['', t('owner.allStatuses')],
              ...notificationStatuses.map((value): [string, string] => [
                value,
                t(`marketingOwner.delivery.${value}`),
              ]),
            ]}
            onChange={(value) => controls.setCriterion('notification_status', value)}
          />
          <DateFilter controls={controls} />
          <ListSelect
            label={t('marketingOwner.deliveryProvider')}
            value={provider ?? ''}
            options={[
              ['', t('marketingOwner.provider.BOTH')],
              ['GOOGLE', t('marketingOwner.provider.GOOGLE')],
              ['APPLE', t('marketingOwner.provider.APPLE')],
            ]}
            onChange={(value) => controls.setCriterion('notification_provider', value)}
          />
        </div>
        <BillingTable
          query={query}
          columns={columns}
          state={controls}
          label={t('marketingOwner.history')}
          filtered={Boolean(search || status || provider || dates.date_from || branch.branchId)}
        />
      </section>
    </>
  )
}
