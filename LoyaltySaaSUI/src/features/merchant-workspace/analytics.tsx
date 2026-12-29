import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Coins, Gift, ReceiptText, UserRoundPlus, Users, Wallet } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import type { DataColumn } from '@/components/shared/data-table'
import { ListSelect } from '@/components/shared/list-controls'
import { readPeriod, type ReportPeriod } from '@/features/dashboard/period'
import { PeriodSelector } from '@/features/dashboard/report-period'
import { Panel, StatGrid } from '@/features/dashboard/sections'
import { BillingTable, QuerySection } from '@/features/subscriptions/list-ui'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import { businessText, formatCurrency, formatInteger } from '@/lib/format'
import {
  useCustomerReport,
  useLoyaltyReport,
  useOwnerApi,
  useOwnerBranch,
  type Schema,
} from './api'
import { InvalidBranch } from './presentation'
import { WorkspaceTabs } from './workspace-tabs'

const Trend = lazy(() => import('@/features/dashboard/charts'))
const RewardAnalytics = lazy(() => import('./reward-analytics'))
const MarketingAnalytics = lazy(() => import('@/features/marketing-owner/analytics'))
const analyticsTabs = ['overview', 'rewards', 'marketing'] as const
const periods = ['TODAY', 'LAST_7_DAYS', 'LAST_30_DAYS', 'THIS_YEAR', 'CUSTOM_RANGE'] as const
const branchSorts = ['registrations', 'visits', 'earned_points', 'redeemed_points'] as const

export function Component() {
  const { t } = useTranslation()
  const branch = useOwnerBranch()
  const [params, setParams] = useSearchParams()
  const period = readPeriod(params, periods)
  if (branch.invalid) return <InvalidBranch />
  return (
    <div className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.ownerAnalytics')}</h1>
      <PeriodSelector
        key={JSON.stringify(period)}
        options={periods}
        value={period}
        update={(next) => {
          const updated = new URLSearchParams(params)
          for (const key of ['start_date', 'end_date', 'page']) updated.delete(key)
          for (const [key, value] of Object.entries(next)) updated.set(key, value)
          setParams(updated, { preventScrollReset: true })
        }}
      />
      <WorkspaceTabs
        items={analyticsTabs}
        initial="overview"
        label="workspace.ownerAnalytics"
        tabLabel={(tab) =>
          t(
            tab === 'marketing'
              ? 'workspace.marketing'
              : tab === 'rewards'
                ? 'workspace.ownerRewards'
                : 'owner.overview',
          )
        }
      >
        {(tab) =>
          tab === 'overview' ? (
            <AnalyticsReports key={branch.branchId ?? 'all'} period={period} />
          ) : (
            <Suspense fallback={<AsyncContent state="loading" />}>
              {tab === 'marketing' ? (
                <MarketingAnalytics period={period} branchId={branch.branchId} />
              ) : (
                <RewardAnalytics
                  key={branch.branchId ?? 'all'}
                  period={period}
                  branchId={branch.branchId}
                />
              )}
            </Suspense>
          )
        }
      </WorkspaceTabs>
    </div>
  )
}

function AnalyticsReports({ period }: { period: ReportPeriod }) {
  const { t } = useTranslation()
  const { language } = useOwnerApi()
  const customers = useCustomerReport(period)
  const loyalty = useLoyaltyReport(period, true)
  const count = (value: number | string | null) =>
    value == null ? '—' : formatInteger(value, language)
  return (
    <>
      <Panel title={t('owner.analyticsCustomers')}>
        <QuerySection query={customers}>
          {(data) => (
            <>
              <StatGrid
                stats={[
                  {
                    label: t('owner.newCustomers'),
                    value: count(data.new_customers.current),
                    icon: UserRoundPlus,
                  },
                  {
                    label: t('owner.activeCustomers'),
                    value: count(data.behavior.active),
                    icon: Users,
                  },
                  {
                    label: t('owner.repeatCustomers'),
                    value: count(data.behavior.repeat_customers),
                    icon: Users,
                  },
                  ...(data.purchases ?? []).map(({ currency, total }) => ({
                    label: t('owner.recordedPurchases', { currency }),
                    value:
                      total.current == null
                        ? '—'
                        : formatCurrency(String(total.current), currency, language),
                    icon: Wallet,
                  })),
                ]}
              />
              <p className="text-sm text-muted-foreground">{t('owner.repeatCustomerDefinition')}</p>
              <Suspense fallback={<AsyncContent state="loading" />}>
                <Trend series={data.charts.filter(({ metric }) => metric === 'new_customers')} />
              </Suspense>
            </>
          )}
        </QuerySection>
      </Panel>
      <QuerySection query={loyalty}>
        {(data) => {
          const totals = data.transaction_counts
          const earn = totals?.EARN ?? 0
          const redeem = totals?.REDEEM ?? 0
          const reversed = totals?.REVERSAL ?? 0
          const stamps = data.activity.program_type === 'STAMPS'
          return (
            <>
              <Panel title={t(stamps ? 'owner.analyticsStamps' : 'owner.analyticsPoints')}>
                <StatGrid
                  stats={[
                    {
                      label: t(stamps ? 'owner.earnedStamps' : 'owner.earned'),
                      value: count(data.activity.earned_points.current),
                      icon: Coins,
                    },
                    {
                      label: t(stamps ? 'owner.redeemedStamps' : 'owner.redeemed'),
                      value: count(data.activity.redeemed_points.current),
                      icon: Gift,
                    },
                    {
                      label: t(stamps ? 'owner.outstandingStamps' : 'owner.outstandingPoints'),
                      value: count(data.outstanding_points),
                      icon: Coins,
                    },
                  ]}
                />
                <Suspense fallback={<AsyncContent state="loading" />}>
                  <Trend
                    unit={data.activity.program_type}
                    series={data.charts.filter(
                      ({ metric }) => metric === 'earned_points' || metric === 'redeemed_points',
                    )}
                  />
                </Suspense>
              </Panel>
              <Panel title={t('workspace.ownerTransactions')}>
                <StatGrid
                  stats={[
                    {
                      label: t('owner.totalTransactions'),
                      value: count(earn + redeem + reversed),
                      icon: ReceiptText,
                    },
                    {
                      label: t('dashboard.metric.transactions_earn'),
                      value: count(earn),
                      icon: Coins,
                    },
                    {
                      label: t('dashboard.metric.transactions_redeem'),
                      value: count(redeem),
                      icon: Gift,
                    },
                    {
                      label: t('dashboard.metric.transactions_reversal'),
                      value: count(reversed),
                      icon: ReceiptText,
                    },
                  ]}
                />
                <Suspense fallback={<AsyncContent state="loading" />}>
                  <Trend
                    series={data.charts.filter(({ metric }) => metric.startsWith('transactions_'))}
                  />
                </Suspense>
              </Panel>
            </>
          )
        }}
      </QuerySection>
      <BranchReport period={period} />
    </>
  )
}

function BranchReport({ period }: { period: ReportPeriod }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const state = useListControls(branchSorts, 'registrations')
  const branchMetric = (sort: (typeof branchSorts)[number]) => {
    if (api.programType === 'STAMPS') {
      if (sort === 'earned_points') return t('owner.earnedStamps')
      if (sort === 'redeemed_points') return t('owner.redeemedStamps')
    }
    return t(`owner.branchMetric.${sort}`)
  }
  const params = {
    ...period,
    page: state.pagination.pageIndex + 1,
    page_size: state.pagination.pageSize,
    sort_by: state.sort,
    direction: state.direction,
    branch_id: branch.branchId,
  }
  const report = useQuery<
    Schema['PerformanceReport'],
    ApiError,
    Schema['PerformanceReport']['performance']
  >({
    queryKey: [...api.key, 'analytics', 'branches', params],
    queryFn: ({ signal }) => api.request('/analytics/merchant/branches', { signal, params }),
    placeholderData: keepPreviousData,
    select: (data) => data.performance,
  })
  const columns: DataColumn<Schema['PerformanceRow']>[] = [
    {
      accessorKey: 'name',
      header: t('owner.branch'),
      cell: ({ row }) => {
        const branch = row.original
        return (
          <bdi>
            {
              businessText(
                { ar: branch.name_ar, en: branch.name_en, legacy: branch.name },
                api.language,
              )?.text
            }
          </bdi>
        )
      },
    },
    ...branchSorts.map((sort): DataColumn<Schema['PerformanceRow']> => ({
      id: sort,
      header: branchMetric(sort),
      cell: ({ row }) =>
        formatInteger(
          (sort === 'registrations' ? row.original.registrations : row.original.activity[sort])
            .current ?? 0,
          api.language,
        ),
    })),
  ]
  return (
    <Panel title={t('owner.branchPerformance')}>
      <ListSelect
        label={t('manage.sortBy')}
        value={state.sort}
        options={branchSorts.map((sort) => [sort, branchMetric(sort)])}
        onChange={(value) => state.setCriterion('sort_by', value)}
      />
      <BillingTable
        query={report}
        columns={columns}
        state={state}
        label={t('owner.branchPerformance')}
        filtered={Boolean(branch.branchId)}
      />
    </Panel>
  )
}
