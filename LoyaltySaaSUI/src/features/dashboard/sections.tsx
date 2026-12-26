import type { UseQueryResult } from '@tanstack/react-query'
import type { LucideIcon } from 'lucide-react'
import { lazy, Suspense, useId, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { translatedField } from '@/features/merchants/data-format'
import { usePreferences } from '@/features/preferences/context'
import { branchBillingPath } from '@/features/subscriptions/api'
import { whatsappLink } from '@/features/subscriptions/format'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { formatCurrency, formatDate, formatInteger } from '@/lib/format'

const Trend = lazy(() => import('./charts'))
type Schema = components['schemas']
type Query<T> = UseQueryResult<T, ApiError>
type Stat = { label: string; value: string; to?: string; icon?: LucideIcon; detail?: string }
const linkStyle = 'text-link underline-offset-2 hover:underline focus-visible:underline'

export function Panel({
  title,
  to,
  children,
}: {
  title: string
  to?: string
  children: ReactNode
}) {
  const { t } = useTranslation()
  const heading = useId()
  return (
    <section aria-labelledby={heading} className="workspace-panel grid content-start gap-4">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={heading} className="text-lg font-bold">
          {title}
        </h2>
        {to && (
          <Link className={`text-sm ${linkStyle}`} to={to}>
            {t('dashboard.view', { section: title })}
          </Link>
        )}
      </header>
      {children}
    </section>
  )
}

export function StatGrid({ stats }: { stats: Stat[] }) {
  return (
    <dl className="grid min-w-0 grid-cols-2 gap-x-3 gap-y-4 sm:grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]">
      {stats.map(({ label, value, to, icon: Icon, detail }) => (
        <div
          key={label}
          className={
            Icon ? 'min-w-0 rounded-xl bg-muted/55 p-3' : 'min-w-0 border-s-2 border-border ps-2.5'
          }
        >
          <dt className="flex min-w-0 items-center gap-2 text-sm font-medium text-muted-foreground">
            {Icon && <Icon className="size-4 shrink-0 text-link" aria-hidden="true" />}
            {to ? (
              <Link className={linkStyle} to={to}>
                {label}
              </Link>
            ) : (
              label
            )}
          </dt>
          <dd className="mt-1 text-xl font-bold wrap-anywhere tabular-nums sm:text-2xl">
            <bdi>{value}</bdi>
          </dd>
          {detail && <dd className="mt-1 text-xs text-muted-foreground">{detail}</dd>}
        </div>
      ))}
    </dl>
  )
}

function TrendPanel({ title, series }: { title: string; series: Schema['Series'][] }) {
  return (
    <section className="grid min-w-0 content-start gap-2 border-t border-border pt-3">
      <h3 className="font-semibold">{title}</h3>
      <Suspense fallback={<AsyncContent state="loading" />}>
        <Trend series={series} />
      </Suspense>
    </section>
  )
}

export function Coverage({ query }: { query: Query<Schema['DashboardCoverage']> }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  return (
    <Panel title={t('dashboard.coverage')} to="/admin/subscriptions">
      <QuerySection query={query}>
        {(data) => (
          <>
            <p className="text-xs text-muted-foreground">
              {t('dashboard.snapshot', { date: formatDate(data.as_of, language, true) })}
            </p>
            <StatGrid
              stats={[
                ...(['ACTIVE', 'TRIAL', 'EXPIRED', 'INACTIVE'] as const).map((status) => ({
                  label: t(`dashboard.status.${status}`),
                  value: formatInteger(data.statuses[status] ?? 0, language),
                  to: `/admin/subscriptions?status=${status}`,
                })),
                {
                  label: t('dashboard.disabledBranches'),
                  value: formatInteger(data.disabled_branches, language),
                },
                {
                  label: t('dashboard.prepaid'),
                  value: formatInteger(data.prepaid_branches, language),
                },
                {
                  label: t('dashboard.trialEndings'),
                  value: formatInteger(data.trial_endings, language),
                },
              ]}
            />
            <div className="grid min-w-0 gap-3 lg:grid-cols-[1fr_2fr]">
              <div className="grid content-start gap-3">
                <div>
                  <h3 className="font-semibold">{t('dashboard.currentPlans')}</h3>
                  <ul className="grid gap-1 text-sm">
                    {Object.entries(data.plans).map(([plan, count]) => (
                      <li key={plan} className="flex justify-between gap-2">
                        <span>{t(`dashboard.plan.${plan}`)}</span>
                        <bdi>{formatInteger(count, language)}</bdi>
                      </li>
                    ))}
                  </ul>
                </div>
                <div>
                  <h3 className="font-semibold">{t('dashboard.expirations')}</h3>
                  <p className="text-xs text-muted-foreground">{t('dashboard.cumulative')}</p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {[1, 3, 7, 14, 30].map((days) => (
                      <Link
                        key={days}
                        className="inline-flex min-h-10 items-center rounded-md border border-border px-2 text-sm text-link"
                        to={`/admin/subscriptions?remaining_days_max=${days}`}
                      >
                        {t('dashboard.within', {
                          count: days,
                          countText: formatInteger(days, language),
                        })}{' '}
                        ·{' '}
                        <bdi className="ms-1 font-bold">
                          {formatInteger(data.upcoming[String(days)] ?? 0, language)}
                        </bdi>
                      </Link>
                    ))}
                  </div>
                </div>
              </div>
              <div className="min-w-0">
                <h3 className="font-semibold">{t('dashboard.attention')}</h3>
                {!data.attention.length && (
                  <p className="text-sm text-muted-foreground">{t('dashboard.noAttention')}</p>
                )}
                <ul className="divide-y divide-border">
                  {data.attention.map((branch) => {
                    const name =
                      translatedField(
                        branch.branch_name,
                        branch.branch_name_ar,
                        branch.branch_name_en,
                        language,
                      ) ?? branch.branch_name
                    const merchant =
                      translatedField(branch.name, branch.name_ar, branch.name_en, language) ??
                      branch.name
                    const expired = branch.status === 'EXPIRED'
                    const trial = branch.status === 'TRIAL'
                    const end = branch.coverage_ends_at
                    const draft =
                      (expired || !trial) && end
                        ? whatsappLink(
                            branch.whatsapp_phone,
                            t('dashboard.reminder', { name, date: formatDate(end, language) }),
                          )
                        : undefined
                    return (
                      <li
                        key={branch.branch_id}
                        className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2 text-sm"
                      >
                        <div className="min-w-0">
                          <Link
                            className={`font-semibold ${linkStyle}`}
                            to={branchBillingPath(branch.merchant_id, branch.branch_id)}
                          >
                            <bdi>{name}</bdi>
                          </Link>
                          <p className="text-xs text-muted-foreground" dir="auto">
                            {merchant}
                          </p>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <span>
                            {t(
                              expired
                                ? 'dashboard.status.EXPIRED'
                                : trial && end === branch.expires_at
                                  ? 'dashboard.trialEnds'
                                  : 'dashboard.coverageEnds',
                            )}
                            {end && (
                              <>
                                {' '}
                                · <bdi>{formatDate(end, language)}</bdi>
                              </>
                            )}
                          </span>
                          {draft && (
                            <a
                              className={linkStyle}
                              href={draft}
                              target="_blank"
                              rel="noopener noreferrer"
                            >
                              {t('dashboard.whatsapp')}
                            </a>
                          )}
                        </div>
                      </li>
                    )
                  })}
                </ul>
              </div>
            </div>
          </>
        )}
      </QuerySection>
    </Panel>
  )
}

export function Finance({ query }: { query: Query<Schema['DashboardFinance']> }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const money = (value: string | number) => formatCurrency(String(value), 'USD', language)
  return (
    <Panel title={t('dashboard.finance')} to="/admin/payments">
      <QuerySection query={query}>
        {(data) => (
          <>
            <StatGrid
              stats={[
                {
                  label: t('dashboard.revenue'),
                  value: data.revenue.current == null ? '–' : money(data.revenue.current),
                },
                {
                  label: t('dashboard.paymentsCount'),
                  value: formatInteger(data.payment_count, language),
                },
                {
                  label: t('dashboard.averagePayment'),
                  value: data.average_payment == null ? '–' : money(data.average_payment),
                },
                {
                  label: t('dashboard.activations'),
                  value: formatInteger(data.paid_activations, language),
                },
                { label: t('dashboard.renewals'), value: formatInteger(data.renewals, language) },
              ]}
            />
            <p className="text-sm text-muted-foreground">
              {t('dashboard.previousRevenue')}{' '}
              <bdi>{data.revenue.previous == null ? '–' : money(data.revenue.previous)}</bdi>
              {data.revenue.percentage != null && (
                <>
                  {' '}
                  ·{' '}
                  <bdi>
                    {new Intl.NumberFormat(language, {
                      style: 'percent',
                      maximumFractionDigits: 2,
                      signDisplay: 'exceptZero',
                    }).format(Number(data.revenue.percentage) / 100)}
                  </bdi>
                </>
              )}
            </p>
            <div className="grid min-w-0 gap-3 lg:grid-cols-2">
              <TrendPanel
                title={t('dashboard.revenueTrend')}
                series={data.charts.filter(({ metric }) => metric === 'subscription_revenue')}
              />
              <TrendPanel
                title={t('dashboard.subscriptionTrend')}
                series={data.charts.filter(({ metric }) => metric !== 'subscription_revenue')}
              />
            </div>
            <div className="grid min-w-0 gap-3 lg:grid-cols-3">
              {(
                [
                  ['byPlan', 'plan', data.by_plan],
                  ['byMethod', 'method', data.by_method],
                ] as const
              ).map(([heading, group, values]) => (
                <section
                  key={heading}
                  className="grid min-w-0 content-start gap-1.5 border-t border-border pt-3"
                >
                  <h3 className="font-semibold">{t(`dashboard.${heading}`)}</h3>
                  <dl className="grid gap-1 text-sm">
                    {Object.entries(values).map(([name, amount]) => (
                      <div key={name} className="flex justify-between gap-2">
                        <dt>{t(`dashboard.${group}.${name}`)}</dt>
                        <dd>
                          <bdi>{money(amount)}</bdi>
                        </dd>
                      </div>
                    ))}
                  </dl>
                </section>
              ))}
              <section className="grid min-w-0 content-start gap-1.5 border-t border-border pt-3">
                <h3 className="font-semibold">{t('dashboard.recentPayments')}</h3>
                {!data.recent.length && (
                  <p className="text-sm text-muted-foreground">{t('dashboard.empty')}</p>
                )}
                <ul className="divide-y divide-border">
                  {data.recent.map((payment) => (
                    <li
                      key={`${payment.batch}/${payment.id}`}
                      className="flex flex-wrap justify-between gap-2 py-2 text-sm"
                    >
                      <div className="min-w-0">
                        <Link
                          className={linkStyle}
                          to={`/admin/payments?${payment.batch ? 'batch_id' : 'search'}=${payment.id}`}
                        >
                          <bdi>
                            {translatedField(
                              payment.name,
                              payment.name_ar,
                              payment.name_en,
                              language,
                            ) ?? payment.name}
                          </bdi>
                        </Link>
                        <p className="text-xs text-muted-foreground">
                          {formatDate(payment.paid_at, language)} ·{' '}
                          {t(`dashboard.method.${payment.payment_method}`)}
                        </p>
                      </div>
                      <bdi className="font-medium">{money(payment.amount)}</bdi>
                    </li>
                  ))}
                </ul>
              </section>
            </div>
          </>
        )}
      </QuerySection>
    </Panel>
  )
}

export function Usage({
  query,
  overview,
}: {
  query: Query<Schema['DashboardUsage']>
  overview?: Schema['AdminOverview']
}) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  return (
    <Panel title={t('dashboard.usage')} to="/admin/merchants">
      {overview && (
        <StatGrid
          stats={(
            [
              ['activeCustomers', overview.activity.customers_served],
              ['visits', overview.activity.visits.current],
              ['earned', overview.activity.earned_points.current],
              ['redeemed', overview.activity.redeemed_points.current],
              ['redemptions', overview.activity.redemptions.current],
              ['reversals', overview.activity.reversals.current],
            ] as const
          ).map(([label, value]) => ({
            label: t(`dashboard.${label}`),
            value: value == null ? '–' : formatInteger(value, language),
          }))}
        />
      )}
      <p className="text-xs text-muted-foreground">{t('dashboard.activityDefinition')}</p>
      <QuerySection query={query}>
        {(data) => (
          <>
            <p className="text-sm text-muted-foreground">
              {t('dashboard.pointsBalance')}{' '}
              <bdi className="font-semibold text-foreground">
                {formatInteger(data.current_points, language)}
              </bdi>
            </p>
            <div className="grid min-w-0 gap-3 lg:grid-cols-2">
              {(
                [
                  ['merchantGrowth', ['new_merchants', 'new_branches']],
                  ['customerGrowth', ['new_customer_records']],
                  ['activityTrend', ['visits', 'redemptions']],
                  ['pointsTrend', ['earned_points', 'redeemed_points']],
                ] as const
              ).map(([label, metrics]) => (
                <TrendPanel
                  key={label}
                  title={t(`dashboard.${label}`)}
                  series={data.charts.filter(({ metric }) => metrics.some((key) => key === metric))}
                />
              ))}
            </div>
            <div className="grid min-w-0 gap-3 md:grid-cols-2">
              <section>
                <h3 className="font-semibold">{t('dashboard.businessTypes')}</h3>
                {!data.business_types.length && (
                  <p className="text-sm text-muted-foreground">{t('dashboard.empty')}</p>
                )}
                <ul className="divide-y divide-border">
                  {data.business_types.map((entry) => (
                    <li
                      key={`${entry.name}/${entry.name_ar}/${entry.name_en}`}
                      className="flex justify-between gap-3 py-2 text-sm"
                    >
                      <bdi>
                        {translatedField(entry.name, entry.name_ar, entry.name_en, language) ??
                          entry.name}
                      </bdi>
                      <bdi>{formatInteger(entry.count, language)}</bdi>
                    </li>
                  ))}
                </ul>
              </section>
              <section>
                <h3 className="font-semibold">{t('dashboard.recentRegistrations')}</h3>
                {!data.recent_registrations.length && (
                  <p className="text-sm text-muted-foreground">{t('dashboard.empty')}</p>
                )}
                <ul className="divide-y divide-border">
                  {data.recent_registrations.map((entry) => (
                    <li
                      key={`${entry.merchant_id}/${entry.branch_id}`}
                      className="flex flex-wrap justify-between gap-2 py-2 text-sm"
                    >
                      <Link
                        className={linkStyle}
                        to={`/admin/merchants/${entry.merchant_id}${entry.branch_id ? `/branches/${entry.branch_id}/edit` : ''}`}
                      >
                        <bdi>
                          {translatedField(entry.name, entry.name_ar, entry.name_en, language) ??
                            entry.name}
                        </bdi>
                      </Link>
                      <span className="text-muted-foreground">
                        {t(
                          entry.branch_id
                            ? 'dashboard.branchRegistration'
                            : 'dashboard.merchantRegistration',
                        )}{' '}
                        · <bdi>{formatDate(entry.at, language)}</bdi>
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            </div>
            <section>
              <h3 className="font-semibold">{t('dashboard.merchantActivity')}</h3>
              {data.merchant_activity.length === 0 && (
                <p className="text-sm text-muted-foreground">{t('dashboard.empty')}</p>
              )}
              <ul className="divide-y divide-border">
                {data.merchant_activity.map((entry) => (
                  <li
                    key={entry.merchant_id}
                    className="flex flex-wrap justify-between gap-2 py-2 text-sm"
                  >
                    <Link className={linkStyle} to={`/admin/merchants/${entry.merchant_id}`}>
                      <bdi>
                        {translatedField(entry.name, entry.name_ar, entry.name_en, language) ??
                          entry.name}
                      </bdi>
                    </Link>
                    <span>
                      {t('dashboard.activityRow', {
                        customers: formatInteger(entry.customers, language),
                        visits: formatInteger(entry.effective_visits, language),
                      })}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          </>
        )}
      </QuerySection>
    </Panel>
  )
}

export function Wallet({ query }: { query: Query<Schema['WalletSummary']> }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  return (
    <Panel title={t('dashboard.wallet')} to="/admin/wallet">
      <QuerySection query={query}>
        {(data) => (
          <>
            <div className="grid gap-1 text-sm">
              {(
                [
                  ['APPLE', data.apple_enabled, data.apple_ready, data.apple_configured],
                  ['GOOGLE', data.google_enabled, data.google_ready, data.google_configured],
                ] as const
              ).map(([provider, enabled, ready, configured]) => (
                <p key={provider}>
                  {t(`monitor.${provider}`)} ·{' '}
                  {t(
                    enabled
                      ? ready
                        ? 'dashboard.providerReady'
                        : 'monitor.UNAVAILABLE'
                      : configured
                        ? 'dashboard.configuredDisabled'
                        : 'monitor.disabled',
                  )}
                </p>
              ))}
              <p>
                {t('monitor.worker')} · {t(`monitor.${data.worker_status}`)}
              </p>
              <p>
                {t('dashboard.lastCompleted')} ·{' '}
                {data.last_completed_at
                  ? formatDate(data.last_completed_at, language, true)
                  : t('monitor.UNKNOWN')}
              </p>
            </div>
            <StatGrid
              stats={(
                [
                  ['appleRegistered', data.apple_registered],
                  ['googleRecords', data.google_records],
                  ['PENDING', data.pending],
                  ['FAILED', data.failed],
                ] as const
              ).map(([key, count]) => ({
                label: t(`monitor.${key}`),
                value: formatInteger(count, language),
                to: key === 'FAILED' ? '/admin/wallet?view=jobs&status=FAILED' : undefined,
              }))}
            />
          </>
        )}
      </QuerySection>
    </Panel>
  )
}

export function Marketing({ query }: { query: Query<Schema['CampaignSummary']> }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  return (
    <Panel title={t('dashboard.marketing')} to="/admin/marketing">
      <QuerySection query={query}>
        {(data) => (
          <>
            <p className="text-sm text-muted-foreground">{t('dashboard.consentBlocked')}</p>
            <StatGrid
              stats={(
                [
                  [
                    'campaigns',
                    Object.values(data.states).reduce((total, count) => total + count, 0),
                  ],
                  ['scheduled', data.states.SCHEDULED ?? 0],
                  ['processing', data.states.SENDING ?? 0],
                  ['failedCampaigns', data.states.FAILED ?? 0],
                  ['providerAccepted', data.recipient_states.ACCEPTED ?? 0],
                ] as const
              ).map(([label, count]) => ({
                label: t(`dashboard.${label}`),
                value: formatInteger(count, language),
              }))}
            />
          </>
        )}
      </QuerySection>
    </Panel>
  )
}
