import { useQuery } from '@tanstack/react-query'
import { CreditCard, Megaphone, Plus, ReceiptText, Store, WalletCards } from 'lucide-react'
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
import { PeriodSelector } from './report-period'
import { Coverage, Finance, Marketing, Panel, StatGrid, Usage, Wallet } from './sections'

type Schema = components['schemas']
const quickActions = [
  ['createMerchant', '/admin/merchants/new', Plus],
  ['merchants', '/admin/merchants', Store],
  ['subscriptions', '/admin/subscriptions', CreditCard],
  ['payments', '/admin/payments', ReceiptText],
  ['wallet', '/admin/wallet', WalletCards],
  ['marketing', '/admin/marketing', Megaphone],
] as const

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

function useReport<T>(path: string, period?: ReportPeriod) {
  const identity = useIdentity()
  const { request } = useSession()
  return useQuery<T, ApiError>({
    queryKey: [...accountQueryKey({ userId: identity.id }), 'dashboard', path, period],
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
  const overview = useReport<Schema['AdminOverview']>('/analytics/admin/overview', period)
  const finance = useReport<Schema['DashboardFinance']>(
    '/analytics/admin/dashboard/finance',
    period,
  )
  const coverage = useReport<Schema['DashboardCoverage']>('/analytics/admin/dashboard/coverage')
  const usage = useReport<Schema['DashboardUsage']>('/analytics/admin/dashboard/usage', period)
  const wallet = useReport<Schema['WalletSummary']>('/admin/wallet/summary')
  const marketing = useReport<Schema['CampaignSummary']>('/admin/marketing/summary')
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
        <PeriodSelector
          key={JSON.stringify(period)}
          value={period}
          update={(next) =>
            setSearch(new URLSearchParams(Object.entries(next)), { preventScrollReset: true })
          }
        />
      </header>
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
                    to: '/admin/merchants',
                  },
                  {
                    label: t('dashboard.activeMerchants'),
                    value: formatInteger(data.active_merchants, language),
                    to: '/admin/merchants?is_active=true',
                  },
                  {
                    label: t('dashboard.disabledMerchants'),
                    value: formatInteger(data.inactive_merchants, language),
                  },
                  { label: t('dashboard.branches'), value: formatInteger(data.branches, language) },
                  {
                    label: t('dashboard.activeBranches'),
                    value: formatInteger(data.active_branches, language),
                  },
                  {
                    label: t('dashboard.disabledBranchStatus'),
                    value: formatInteger(data.inactive_branches, language),
                  },
                  {
                    label: t('dashboard.customers'),
                    value: formatInteger(data.customer_records, language),
                  },
                  {
                    label: t('dashboard.newCustomers'),
                    value:
                      data.new_customer_records.current == null
                        ? '–'
                        : formatInteger(data.new_customer_records.current, language),
                  },
                  {
                    label: t('dashboard.newMerchants'),
                    value:
                      data.new_merchants.current == null
                        ? '–'
                        : formatInteger(data.new_merchants.current, language),
                  },
                  {
                    label: t('dashboard.revenue'),
                    value:
                      data.revenue.current == null
                        ? '–'
                        : formatCurrency(String(data.revenue.current), 'USD', language),
                    to: '/admin/payments',
                  },
                ]}
              />
            </>
          )}
        </QuerySection>
      </Panel>
      <Coverage query={coverage} />
      <nav aria-label={t('dashboard.quickActions')} className="flex flex-wrap gap-2">
        {quickActions.map(([key, path, Icon], index) => (
          <Button key={key} asChild variant={index === 0 ? 'primary' : 'outline'}>
            <Link to={path}>
              <Icon aria-hidden size={16} />
              {t(`dashboard.${key}`)}
            </Link>
          </Button>
        ))}
      </nav>
      <Finance query={finance} />
      <Usage query={usage} overview={overview.data} />
      <div className="grid min-w-0 gap-4 md:grid-cols-2">
        <Wallet query={wallet} />
        <Marketing query={marketing} />
      </div>
    </div>
  )
}
