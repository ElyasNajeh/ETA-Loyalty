import { useQuery } from '@tanstack/react-query'
import { Coins, Gift, QrCode, ReceiptText, Store, UserRoundPlus, Users } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useOutletContext, useSearchParams } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { Button } from '@/components/ui/button'
import { useIdentity } from '@/features/auth/context'
import { readPeriod, type Preset } from '@/features/dashboard/period'
import { PeriodSelector } from '@/features/dashboard/report-period'
import { Panel, StatGrid } from '@/features/dashboard/sections'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import type { ApiError } from '@/lib/api/errors'
import { formatDate, formatInteger } from '@/lib/format'
import { branchName, branchOperational, useOwnerApi, useOwnerBranch, type Schema } from './api'
import { CoverageStatus, InvalidBranch } from './presentation'

const Trend = lazy(() => import('@/features/dashboard/charts'))
const Operations = lazy(() => import('./operations'))
const ownerPeriods = [
  'TODAY',
  'LAST_7_DAYS',
  'LAST_30_DAYS',
  'THIS_YEAR',
  'CUSTOM_RANGE',
] as const satisfies readonly Preset[]
const actions = [
  ['scan', QrCode],
  ['register', UserRoundPlus],
  ['earn', Coins],
  ['redeem', Gift],
] as const
type Action = (typeof actions)[number][0]
type Dashboard = Schema['MerchantDashboard']

export function Component() {
  const { t } = useTranslation()
  const identity = useIdentity()
  const branding = useOutletContext<WorkspaceBranding>()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const [params, setParams] = useSearchParams()
  const period = readPeriod(params, ownerPeriods)
  const query = useQuery<Dashboard, ApiError>({
    queryKey: [...api.key, 'dashboard', branch.branchId, period],
    enabled: !branch.invalid,
    queryFn: ({ signal }) =>
      api.request('/analytics/merchant/dashboard', {
        signal,
        params: { ...period, branch_id: branch.branchId },
      }),
  })
  return (
    <div className="grid min-w-0 gap-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">
            {t('workspace.dashboard')}
          </h1>
          <p className="text-sm text-muted-foreground" dir="auto">
            {identity.full_name}
          </p>
          {branding.merchantName && (
            <p className="text-sm font-medium" dir="auto">
              {branding.merchantName}
            </p>
          )}
          <Link className="text-sm text-link hover:underline" to={branch.link('/merchant/account')}>
            {t('auth.account')}
          </Link>
        </div>
        <PeriodSelector
          key={JSON.stringify(period)}
          options={ownerPeriods}
          value={period}
          update={(next) => {
            const filters = new URLSearchParams(Object.entries(next))
            if (branch.selected) filters.set('branch', branch.selected)
            setParams(filters, { preventScrollReset: true })
          }}
        />
      </header>
      {branch.invalid ? (
        <InvalidBranch />
      ) : (
        <QuerySection query={query}>
          {(data) => (
            <Overview key={branch.branchId ?? 'all'} data={data} branchId={branch.branchId} />
          )}
        </QuerySection>
      )}
    </div>
  )
}

function Overview({ data, branchId }: { data: Dashboard; branchId?: string }) {
  const { t } = useTranslation()
  const { language } = useOwnerApi()
  const context = useOwnerBranch()
  const [action, setAction] = useState<Action>()
  const selected = branchId ? data.alerts.find((row) => row.branch_id === branchId) : undefined
  const operational = selected && branchOperational(selected)
  return (
    <>
      <Panel title={t('owner.overview')}>
        <StatGrid
          stats={[
            {
              label: t('owner.totalCustomers'),
              value: formatInteger(data.total_customers, language),
              icon: Users,
            },
            {
              label: t('owner.newCustomers'),
              value: formatInteger(data.new_customers, language),
              icon: UserRoundPlus,
            },
            {
              label: t('owner.earned'),
              value: formatInteger(data.earned_points, language),
              icon: Coins,
            },
            {
              label: t('owner.redeemed'),
              value: formatInteger(data.redeemed_points, language),
              icon: Gift,
            },
            {
              label: t('owner.totalTransactions'),
              value: formatInteger(data.total_transactions, language),
              icon: ReceiptText,
            },
            {
              label: t('owner.activeBranches'),
              value: formatInteger(data.active_branches, language),
              icon: Store,
            },
          ]}
        />
        <p className="text-xs text-muted-foreground">{t('owner.metricScope')}</p>
      </Panel>
      <Panel title={t('owner.quickActions')}>
        {!operational && (
          <p className="text-sm text-muted-foreground" role="status">
            {t(branchId ? 'owner.branchOperationsUnavailable' : 'owner.chooseBranchForActions')}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          {actions.map(([item, Icon]) => (
            <Button
              key={item}
              variant="outline"
              disabled={!operational}
              onClick={() => setAction(item)}
            >
              <Icon className="size-4" aria-hidden="true" />
              {t(`owner.action.${item}`)}
            </Button>
          ))}
        </div>
      </Panel>
      {branchId && operational && action && (
        <Suspense fallback={<AsyncContent state="loading" />}>
          <Operations action={action} branchId={branchId} close={() => setAction(undefined)} />
        </Suspense>
      )}
      <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <Panel title={t('owner.activity')}>
          <Suspense fallback={<AsyncContent state="loading" />}>
            <Trend series={data.charts} />
          </Suspense>
        </Panel>
        <Panel title={t('owner.subscriptionAlerts')}>
          {data.alerts.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('owner.noAlerts')}</p>
          ) : (
            <ul className="grid divide-y divide-border">
              {data.alerts.map((row) => (
                <li
                  key={row.branch_id}
                  className="flex flex-wrap items-center justify-between gap-1 py-2"
                >
                  <bdi className="font-medium">{branchName(row, language)}</bdi>
                  <CoverageStatus branch={row} />
                  {row.coverage_ends_at && (
                    <span className="w-full text-sm text-muted-foreground">
                      {t(
                        row.status === 'EXPIRED'
                          ? 'owner.coverageExpiredOn'
                          : 'owner.coverageEndsOn',
                        { date: formatDate(row.coverage_ends_at, language) },
                      )}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
          <Link className="text-link underline text-sm" to={context.link('/merchant/subscription')}>
            {t('workspace.ownerSubscription')}
          </Link>
        </Panel>
      </div>
      <Panel title={t('owner.recent')}>
        {data.recent_transactions.length ? (
          <ul className="grid divide-y divide-border">
            {data.recent_transactions.map((row) => (
              <li
                key={row.id}
                className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 py-3 text-sm sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]"
              >
                <bdi className="wrap-anywhere font-semibold">{row.customer_name}</bdi>
                <bdi className="text-end font-semibold tabular-nums sm:col-start-3">
                  {formatInteger(row.points_delta, language)}
                </bdi>
                <bdi className="wrap-anywhere text-muted-foreground sm:row-start-1 sm:col-start-2">
                  {branchName(row, language)}
                </bdi>
                <span>{t(`owner.transaction.${row.transaction_type}`)}</span>
                <time className="text-muted-foreground" dateTime={row.created_at}>
                  {formatDate(row.created_at, language, true)}
                </time>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">{t('owner.noTransactions')}</p>
        )}
      </Panel>
    </>
  )
}
