import { useQuery } from '@tanstack/react-query'
import { Coins, Gift, ReceiptText, Store, UserRoundPlus, Users } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useOutletContext, useSearchParams } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { useIdentity } from '@/features/auth/context'
import { readPeriod, type Preset } from '@/features/dashboard/period'
import { PeriodSelector } from '@/features/dashboard/report-period'
import { Panel, StatGrid } from '@/features/dashboard/sections'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import type { ApiError } from '@/lib/api/errors'
import { formatCurrency, formatDate, formatInteger } from '@/lib/format'
import { branchName, branchOperational, useOwnerApi, useOwnerBranch, type Schema } from './api'
import { CoverageStatus, InvalidBranch } from './presentation'
import { WorkspaceTabs } from './workspace-tabs'
import { transactionLabel } from './loyalty-input'

const Trend = lazy(() => import('@/features/dashboard/charts'))
import { OperationActions } from './operation-actions'
const ownerPeriods = [
  'TODAY',
  'LAST_7_DAYS',
  'LAST_30_DAYS',
  'THIS_YEAR',
  'CUSTOM_RANGE',
] as const satisfies readonly Preset[]
const tabs = ['overview', 'loyalty', 'transactions', 'coverage'] as const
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
        </div>
        <PeriodSelector
          key={JSON.stringify(period)}
          options={ownerPeriods}
          value={period}
          update={(next) => {
            const filters = new URLSearchParams(Object.entries(next))
            const tab = params.get('tab')
            if (tab) filters.set('tab', tab)
            if (branch.selected) filters.set('branch', branch.selected)
            setParams(filters, { preventScrollReset: true })
          }}
        />
      </header>
      {branch.invalid ? (
        <InvalidBranch />
      ) : (
        <WorkspaceTabs
          items={tabs}
          initial="overview"
          label="workspace.dashboard"
          tabLabel={(tab) => t(`owner.dashboardTabs.${tab}`)}
        >
          {(tab) => (
            <QuerySection query={query}>
              {(data) => <DashboardTab data={data} branchId={branch.branchId} tab={tab} />}
            </QuerySection>
          )}
        </WorkspaceTabs>
      )}
    </div>
  )
}

function DashboardTab({
  data,
  branchId,
  tab,
}: {
  data: Dashboard
  branchId?: string
  tab: (typeof tabs)[number]
}) {
  const { t } = useTranslation()
  const { language } = useOwnerApi()
  const context = useOwnerBranch()
  const selected = branchId ? data.alerts.find((row) => row.branch_id === branchId) : undefined
  const operational = selected && branchOperational(selected)
  if (tab === 'overview')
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
                label: t('owner.activeBranches'),
                value: formatInteger(data.active_branches, language),
                icon: Store,
              },
            ]}
          />
          <p className="text-xs text-muted-foreground">{t('owner.dashboardCustomerScope')}</p>
        </Panel>
        <Panel title={t('owner.quickActions')}>
          <OperationActions
            branchId={branchId}
            operational={Boolean(operational)}
            programType={data.program_type}
          />
        </Panel>
      </>
    )
  if (tab === 'loyalty')
    return (
      <Panel title={t('owner.activity')}>
        <StatGrid
          stats={[
            {
              label: t(data.program_type === 'STAMPS' ? 'owner.earnedStamps' : 'owner.earned'),
              value: formatInteger(data.earned_points, language),
              icon: Coins,
            },
            {
              label: t(data.program_type === 'STAMPS' ? 'owner.redeemedStamps' : 'owner.redeemed'),
              value: formatInteger(data.redeemed_points, language),
              icon: Gift,
            },
          ]}
        />
        <Suspense fallback={<AsyncContent state="loading" />}>
          <Trend series={data.charts} unit={data.program_type} />
        </Suspense>
      </Panel>
    )
  if (tab === 'coverage')
    return (
      <Panel title={t('owner.subscriptionAlerts')}>
        <p className="text-sm text-muted-foreground">{t('owner.dashboardCurrentCoverage')}</p>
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
                      row.status === 'EXPIRED' ? 'owner.coverageExpiredOn' : 'owner.coverageEndsOn',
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
    )
  return (
    <Panel title={t('owner.recent')}>
      <p className="text-sm text-muted-foreground">{t('owner.dashboardPurchaseScope')}</p>
      <StatGrid
        stats={[
          {
            label: t('owner.totalTransactions'),
            value: formatInteger(data.total_transactions, language),
            icon: ReceiptText,
          },
          ...(data.purchases ?? []).map(({ currency, total }) => ({
            label: `${t('owner.transactionPurchase')} · ${currency}`,
            value: formatCurrency(String(total.current), currency, language),
            icon: ReceiptText,
          })),
        ]}
      />
      {data.recent_transactions.length ? (
        <ul className="grid divide-y divide-border">
          {data.recent_transactions.map((row) => (
            <li
              key={row.id}
              className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 py-3 text-sm sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]"
            >
              <bdi className="wrap-anywhere font-semibold">{row.customer_name}</bdi>
              <div className="grid min-w-0 text-end font-semibold tabular-nums sm:col-start-3">
                <bdi>
                  {formatInteger(row.points_delta, language)}{' '}
                  {t(`owner.unit.${row.program_type ?? 'POINTS'}`)}
                </bdi>
                {row.purchase_amount != null && row.currency && (
                  <bdi className="text-xs text-muted-foreground">
                    {formatCurrency(row.purchase_amount, row.currency, language)}
                  </bdi>
                )}
              </div>
              <bdi className="wrap-anywhere text-muted-foreground sm:row-start-1 sm:col-start-2">
                {branchName(row, language)}
              </bdi>
              <span>{t(transactionLabel(row.transaction_type, row.program_type, row))}</span>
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
  )
}
