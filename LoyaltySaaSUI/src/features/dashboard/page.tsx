import { useQuery } from '@tanstack/react-query'
import { Building2, CreditCard, Plus, Store, UsersRound } from 'lucide-react'
import { useLayoutEffect, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Button } from '@/components/ui/button'
import { useIdentity, useSession } from '@/features/auth/context'
import { usePreferences } from '@/features/preferences/context'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { accountQueryKey } from '@/lib/api/query'
import { formatCurrency, formatDate, formatInteger } from '@/lib/format'
import ar from './ar.json'
import en from './en.json'
import { readPeriod, type ReportPeriod } from './period'
import { WorkspaceTabs } from '@/features/merchant-workspace/workspace-tabs'
import { PeriodSelector } from './report-period'
import { Coverage, Finance, Marketing, Panel, StatGrid, Usage, Wallet } from './sections'

type Schema = components['schemas']
export function Component() {
  const { i18n } = useTranslation()
  const ready = useSyncExternalStore(
    (notify) => {
      i18n.store.on('added', notify)
      return () => i18n.store.off('added', notify)
    },
    () => Boolean(i18n.getResource('en', 'translation', 'dashboard.title')),
  )
  useLayoutEffect(() => {
    if (ready) return
    i18n.addResourceBundle('ar', 'translation', { dashboard: ar }, true)
    i18n.addResourceBundle('en', 'translation', { dashboard: en }, true)
  }, [i18n, ready])
  return ready ? <Dashboard /> : null
}

const tabs = ['overview', 'subscriptions', 'revenue', 'loyalty', 'operations'] as const
function useReport<T>(path: string, enabled: boolean, period?: ReportPeriod) {
  const identity = useIdentity()
  const { request } = useSession()
  return useQuery<T, ApiError>({
    queryKey: [...accountQueryKey({ userId: identity.id }), 'dashboard', path, period],
    enabled,
    queryFn: ({ signal }) => request(path, { signal, params: period }),
  })
}

function Dashboard() {
  const { t } = useTranslation()
  const identity = useIdentity()
  const {
    preferences: { language },
  } = usePreferences()
  const [search, setSearch] = useSearchParams()
  const period = readPeriod(search)
  const requested = search.get('tab')
  const tab = tabs.find((item) => item === requested) ?? 'overview'
  const overview = useReport<Schema['AdminOverview']>(
    '/analytics/admin/overview',
    tab === 'overview' || tab === 'loyalty',
    period,
  )
  const finance = useReport<Schema['DashboardFinance']>(
    '/analytics/admin/dashboard/finance',
    tab === 'revenue',
    period,
  )
  const coverage = useReport<Schema['DashboardCoverage']>(
    '/analytics/admin/dashboard/coverage',
    tab === 'subscriptions',
  )
  const usage = useReport<Schema['DashboardUsage']>(
    '/analytics/admin/dashboard/usage',
    tab === 'loyalty',
    period,
  )
  const wallet = useReport<Schema['WalletSummary']>('/admin/wallet/summary', tab === 'operations')
  const marketing = useReport<Schema['CampaignSummary']>(
    '/admin/marketing/summary',
    tab === 'operations',
  )
  return (
    <div className="grid min-w-0 gap-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">{t('dashboard.title')}</h1>
          <p className="text-sm text-muted-foreground" dir="auto">
            {identity.full_name}
          </p>
          <Link className="text-sm text-link hover:underline" to="/admin/account">
            {t('auth.account')}
          </Link>
        </div>
        <div className="flex min-w-0 flex-wrap items-end gap-2">
          <PeriodSelector
            key={JSON.stringify(period)}
            value={period}
            update={(next) => {
              const filters = new URLSearchParams(Object.entries(next))
              if (requested) filters.set('tab', requested)
              setSearch(filters, { preventScrollReset: true })
            }}
          />
          <Button asChild>
            <Link to="/admin/merchants/new">
              <Plus size={16} aria-hidden="true" />
              {t('dashboard.createMerchant')}
            </Link>
          </Button>
        </div>
      </header>
      <WorkspaceTabs
        items={tabs}
        initial="overview"
        label="dashboard.title"
        tabLabel={(item) => t(`dashboard.tabs.${item}`)}
      >
        {(selected) => {
          switch (selected) {
            case 'subscriptions':
              return (
                <>
                  <p className="text-sm text-muted-foreground">{t('dashboard.currentSnapshot')}</p>
                  <Coverage query={coverage} />
                </>
              )
            case 'revenue':
              return <Finance query={finance} />
            case 'loyalty':
              return <Usage query={usage} overview={overview.data} />
            case 'operations':
              return (
                <>
                  <p className="text-sm text-muted-foreground">{t('dashboard.currentSnapshot')}</p>
                  <div className="grid min-w-0 gap-4 md:grid-cols-2">
                    <Wallet query={wallet} />
                    <Marketing query={marketing} />
                  </div>
                </>
              )
            default:
              return (
                <Panel title={t('dashboard.overview')}>
                  <QuerySection query={overview}>
                    {(data) => (
                      <>
                        <p className="text-xs text-muted-foreground">
                          {data.period.current.start &&
                            `${formatDate(data.period.current.start, language)} – `}
                          {formatDate(
                            new Date(
                              Math.max(
                                Date.parse(data.period.current.start ?? data.period.current.end),
                                Date.parse(data.period.current.end) - 1,
                              ),
                            ).toISOString(),
                            language,
                          )}{' '}
                          · {t('dashboard.businessTime')}
                        </p>
                        <StatGrid
                          stats={[
                            {
                              label: t('dashboard.merchants'),
                              value: formatInteger(data.merchants, language),
                              icon: Store,
                              detail: t('dashboard.administrationBreakdown', {
                                active: formatInteger(data.active_merchants, language),
                                disabled: formatInteger(data.inactive_merchants, language),
                              }),
                              to: '/admin/merchants',
                            },
                            {
                              label: t('dashboard.branches'),
                              value: formatInteger(data.branches, language),
                              icon: Building2,
                              detail: t('dashboard.administrationBreakdown', {
                                active: formatInteger(data.active_branches, language),
                                disabled: formatInteger(data.inactive_branches, language),
                              }),
                            },
                            {
                              label: t('dashboard.customers'),
                              value: formatInteger(data.customer_records, language),
                              icon: UsersRound,
                              detail:
                                data.new_customer_records.current == null
                                  ? undefined
                                  : t('dashboard.newDuringPeriod', {
                                      value: formatInteger(
                                        data.new_customer_records.current,
                                        language,
                                      ),
                                    }),
                            },
                            {
                              label: t('dashboard.revenue'),
                              value:
                                data.revenue.current == null
                                  ? '?'
                                  : formatCurrency(String(data.revenue.current), 'USD', language),
                              icon: CreditCard,
                              to: '/admin/payments',
                            },
                          ]}
                        />
                      </>
                    )}
                  </QuerySection>
                </Panel>
              )
          }
        }}
      </WorkspaceTabs>
    </div>
  )
}
