import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { NavLink, Outlet, useParams } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { usePreferences } from '@/features/preferences/context'
import type { components } from '@/lib/api/generated'
import type { ApiError } from '@/lib/api/errors'
import { formatDate } from '@/lib/format'
import {
  merchantApi,
  merchantPath,
  merchantsPath,
  useMerchantsApi,
  useMerchant,
  validId,
} from './api'
import { MerchantLogo, PageHeader, StatusBadge } from './presentation'
import { merchantName, translatedField } from './data-format'

export function MerchantDetail() {
  const { t } = useTranslation()
  const { merchantId = '' } = useParams()
  const {
    preferences: { language },
  } = usePreferences()
  const query = useMerchant(merchantId)
  const merchant = query.data
  const base = merchantPath(merchantId)
  if (!validId(merchantId))
    return (
      <AsyncContent
        state="error"
        title={t('feedback.notFoundTitle')}
        description={t('feedback.notFoundDescription')}
      />
    )
  return (
    <>
      <PageHeader
        title={merchant ? merchantName(merchant, language) : t('manage.merchantDetails')}
        back={{ to: merchantsPath, label: t('workspace.merchants') }}
        action={
          merchant && (
            <div className="flex items-center gap-2">
              <MerchantLogo merchant={merchant} name={merchantName(merchant, language)} />
              <StatusBadge active={merchant.is_active} />
            </div>
          )
        }
      />
      {query.error && !merchant ? (
        <AsyncContent
          state="error"
          title={t('feedback.errorTitle')}
          description={t('feedback.errorDescription')}
          error={query.error}
          retry={() => void query.refetch()}
        />
      ) : (
        <>
          {!merchant && <AsyncContent state="loading" />}
          <div hidden={!merchant}>
            <nav
              aria-label={t('manage.merchantSections')}
              className="mb-4 flex flex-wrap gap-1.5 border-b border-border pb-2"
            >
              {(
                [
                  ['', 'overview'],
                  ['/branches', 'branches'],
                  ['/owner', 'owner'],
                  ['/subscription', 'subscription'],
                  ['/edit', 'editMerchant'],
                ] as const
              ).map(([path, label]) => (
                <NavLink
                  end={!path}
                  to={`${base}${path}`}
                  key={path}
                  className="inline-flex min-h-11 items-center rounded-lg px-3 text-sm font-semibold text-muted-foreground hover:bg-muted aria-[current=page]:bg-muted aria-[current=page]:text-foreground"
                >
                  {t(`manage.${label}`)}
                </NavLink>
              ))}
            </nav>
            <Outlet />
          </div>
        </>
      )}
    </>
  )
}

export function Details({
  rows,
}: {
  rows: ReadonlyArray<readonly [string, string | null | undefined]>
}) {
  const { t } = useTranslation()
  return (
    <dl className="grid gap-x-6 gap-y-4 sm:grid-cols-2">
      {rows.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-xs font-semibold text-muted-foreground">{label}</dt>
          <dd className="wrap-anywhere whitespace-pre-line">
            <bdi>{value || t('manage.unavailableValue')}</bdi>
          </dd>
        </div>
      ))}
    </dl>
  )
}

export function MerchantOverview() {
  const { t } = useTranslation()
  const { merchantId = '' } = useParams()
  const {
    preferences: { language },
  } = usePreferences()
  const { data: merchant } = useMerchant(merchantId)
  const api = useMerchantsApi()
  const subscription = useQuery<components['schemas']['SubscriptionView'], ApiError>({
    queryKey: [...api.detail(merchantId), 'subscription'],
    enabled: validId(merchantId),
    queryFn: ({ signal }) => api.request(`${merchantApi(merchantId)}/subscription`, { signal }),
  })
  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
      {merchant && (
        <section className="account-card grid gap-4">
          <h2 className="text-xl font-bold">{t('manage.overview')}</h2>
          <Details
            rows={[
              [
                t('manage.businessType'),
                translatedField(
                  merchant.business_type,
                  merchant.business_type_ar,
                  merchant.business_type_en,
                  language,
                ),
              ],
              [t('manage.slug'), merchant.slug],
              [t('manage.phone'), merchant.phone],
              [t('auth.email'), merchant.email],
              [t('manage.sort.created_at'), formatDate(merchant.created_at, language)],
              [
                t('manage.description'),
                translatedField(
                  merchant.description,
                  merchant.description_ar,
                  merchant.description_en,
                  language,
                ),
              ],
            ]}
          />
        </section>
      )}
      <section className="account-card grid content-start gap-4">
        <h2 className="text-xl font-bold">{t('manage.subscription')}</h2>
        {subscription.isPending ? (
          <AsyncContent state="loading" />
        ) : subscription.error ? (
          <AsyncContent
            state="error"
            title={t('feedback.errorTitle')}
            description={t('feedback.errorDescription')}
            error={subscription.error}
            retry={() => void subscription.refetch()}
          />
        ) : (
          <Details
            rows={[
              [
                t('manage.subscriptionStatus'),
                t(`manage.subscriptionStates.${subscription.data.status}`),
              ],
              [
                t('manage.coverageEnds'),
                subscription.data.coverage_ends_at
                  ? formatDate(subscription.data.coverage_ends_at, language)
                  : undefined,
              ],
            ]}
          />
        )}
      </section>
    </div>
  )
}
