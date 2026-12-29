import { keepPreviousData, queryOptions, useQuery } from '@tanstack/react-query'
import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { AsyncContent } from '@/components/shared/async-content'
import type { DataColumn } from '@/components/shared/data-table'
import type { ReportPeriod } from '@/features/dashboard/period'
import { Panel } from '@/features/dashboard/sections'
import { BillingTable, Metrics, QuerySection } from '@/features/subscriptions/list-ui'
import { useListControls } from '@/hooks/use-list-controls'
import type { ApiError } from '@/lib/api/errors'
import { businessText, formatInteger } from '@/lib/format'
import { useOwnerApi, type Schema } from './api'

const Trend = lazy(() => import('@/features/dashboard/charts'))
const sort = ['count'] as const

export default function RewardAnalytics({
  period,
  branchId,
}: {
  period: ReportPeriod
  branchId?: string
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const state = useListControls(sort, 'count')
  const scope = { ...period, branch_id: branchId }
  const page = { page: state.pagination.pageIndex + 1, page_size: state.pagination.pageSize }
  const options = queryOptions<Schema['LoyaltyReport'], ApiError>({
    queryKey: [...api.key, 'analytics', 'reward-activity', scope, page],
    queryFn: ({ signal }) =>
      api.request('/analytics/merchant/loyalty', {
        signal,
        params: { ...scope, ...page, include_reward_counts: true },
      }),
    placeholderData: keepPreviousData,
  })
  const query = useQuery(options)
  const ranks = useQuery({
    ...options,
    select: (data) => ({
      ...data.rewards,
      items: data.rewards.items.map((row) => ({ ...row, id: row.reward_id })),
    }),
  })
  const branches = useQuery<Schema['PerformanceReport'], ApiError>({
    queryKey: [...api.key, 'analytics', 'reward-branches', scope],
    queryFn: ({ signal }) =>
      api.request('/analytics/merchant/branches', {
        signal,
        params: { ...scope, page_size: 5, sort_by: 'redeemed_points', direction: 'desc' },
      }),
  })
  const number = (value?: number | string | null) =>
    value == null ? '—' : formatInteger(value, api.language)
  const display = ({
    name,
    name_ar,
    name_en,
  }: {
    name: string
    name_ar?: string | null
    name_en?: string | null
  }) => businessText({ legacy: name, ar: name_ar, en: name_en }, api.language)?.text
  const columns: DataColumn<Schema['RewardRank'] & { id: string }>[] = [
    {
      accessorKey: 'name',
      header: t('owner.rewardName'),
      cell: ({ row }) => <bdi>{display(row.original)}</bdi>,
    },
    {
      accessorKey: 'count',
      header: t('owner.rewardRedemptions'),
      cell: ({ row }) => number(row.original.count),
    },
  ]
  return (
    <>
      <Panel title={t('owner.rewardActivity')}>
        <QuerySection query={query}>
          {(data) => (
            <>
              <Metrics
                values={[
                  [t('owner.rewardTotal'), number(data.reward_count)],
                  [t('owner.rewardActive'), number(data.active_reward_count)],
                  [t('owner.rewardRedemptions'), number(data.activity.redemptions.current)],
                  [
                    t(
                      data.activity.program_type === 'STAMPS'
                        ? 'owner.redeemedStamps'
                        : 'owner.redeemed',
                    ),
                    number(data.activity.redeemed_points.current),
                  ],
                ]}
              />
              <p className="text-sm text-muted-foreground">{t('owner.rewardAnalyticsScope')}</p>
              <Suspense fallback={<AsyncContent state="loading" />}>
                <Trend
                  unit={data.activity.program_type}
                  series={data.charts.filter(
                    ({ metric }) => metric === 'redemptions' || metric === 'redeemed_points',
                  )}
                />
              </Suspense>
            </>
          )}
        </QuerySection>
      </Panel>
      <Panel title={t('owner.rewardRanking')}>
        <BillingTable
          query={ranks}
          columns={columns}
          state={state}
          label={t('owner.rewardRanking')}
          filtered={Boolean(branchId)}
        />
      </Panel>
      <Panel
        title={t(
          api.programType === 'STAMPS' ? 'owner.rewardTopStampBranches' : 'owner.rewardTopBranches',
        )}
      >
        <QuerySection query={branches}>
          {(data) =>
            data.performance.items.length > 0 ? (
              <ul className="divide-y divide-border">
                {data.performance.items.map((branch) => (
                  <li
                    key={branch.id}
                    className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3"
                  >
                    <bdi className="font-semibold">{display(branch)}</bdi>
                    <span>
                      {t(
                        branch.activity.program_type === 'STAMPS'
                          ? 'owner.rewardStampBranchValue'
                          : 'owner.rewardBranchValue',
                        {
                          redemptions: number(branch.activity.redemptions.current),
                          points: number(branch.activity.redeemed_points.current),
                        },
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-muted-foreground">{t('billing.noRecords')}</p>
            )
          }
        </QuerySection>
      </Panel>
    </>
  )
}
