import { useQuery } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import * as z from 'zod/mini'
import { LanguageSwitcher } from '@/components/shared/language-switcher'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { FormFailure } from '@/features/auth/form-controls'
import { Button } from '@/components/ui/button'
import { translatedField } from '@/features/merchants/data-format'
import { usePreferences } from '@/features/preferences/context'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { apiRequest } from '@/lib/api/client'
import { apiResourceUrl } from '@/lib/api/config'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { formatInteger } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import appleAr from './badges/apple-ar.svg'
import appleEn from './badges/apple-en.svg'
import googleAr from './badges/google-ar.svg'
import googleEn from './badges/google-en.svg'

type Capabilities = components['schemas']['WalletCapabilities']
type EnrollmentPage = components['schemas']['EnrollmentPage']
type CustomerCard = components['schemas']['CustomerWalletSession']
type RewardsPage = components['schemas']['PaginatedResponse_PublicReward_']
const customerApi = '/public/customers'
const badges = { apple: { ar: appleAr, en: appleEn }, google: { ar: googleAr, en: googleEn } }

export function WalletRewards() {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const { slug = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const requested = Number(params.get('page'))
  const page =
    Number.isSafeInteger(requested) && requested > 0 && requested <= 10000 ? requested : 1
  const valid = /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug)
  const query = useQuery<RewardsPage, ApiError>({
    queryKey: ['public-wallet-rewards', slug, page],
    enabled: valid,
    queryFn: ({ signal }) =>
      apiRequest(`/public/merchants/${slug}/rewards`, { signal, params: { page } }),
  })
  return (
    <Shell title={t('monitor.rewards')}>
      {valid ? (
        <QuerySection query={query}>
          {(data) => (
            <>
              {data.items.length ? (
                <ul className="divide-y divide-border">
                  {data.items.map((reward, index) => {
                    const label =
                      translatedField(reward.name, reward.name_ar, reward.name_en, language) ??
                      reward.name
                    const description = translatedField(
                      reward.description,
                      reward.description_ar,
                      reward.description_en,
                      language,
                    )
                    return (
                      <li key={`${page}-${index}-${reward.name}`} className="grid gap-1 py-3">
                        <h2 className="font-semibold">
                          <bdi>{label}</bdi>
                        </h2>
                        {description && (
                          <p dir="auto" className="text-sm text-muted-foreground">
                            {description}
                          </p>
                        )}
                        <p className="text-sm">
                          {t('monitor.pointsRequired', {
                            points: formatInteger(reward.points_required, language),
                          })}
                        </p>
                      </li>
                    )
                  })}
                </ul>
              ) : (
                <p>{t('monitor.noRewards')}</p>
              )}
              {data.total_pages > 1 && (
                <div className="flex flex-wrap gap-2">
                  <Button
                    variant="outline"
                    disabled={page <= 1}
                    onClick={() => setParams({ page: String(page - 1) })}
                  >
                    {t('monitor.previous')}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={page >= data.total_pages}
                    onClick={() => setParams({ page: String(page + 1) })}
                  >
                    {t('monitor.next')}
                  </Button>
                </div>
              )}
            </>
          )}
        </QuerySection>
      ) : (
        <p>{t('feedback.notFoundDescription')}</p>
      )}
    </Shell>
  )
}

function Shell({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useTranslation()
  return (
    <main className="mx-auto grid min-h-dvh w-full max-w-lg content-start gap-4 p-4 sm:py-10">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <bdi className="font-bold">{t('brand.name')}</bdi>
        <LanguageSwitcher />
      </header>
      <section className="account-card grid gap-4">
        <h1 className="text-2xl font-bold">{title}</h1>
        {children}
      </section>
    </main>
  )
}

export function WalletLanding() {
  const { t } = useTranslation()
  return (
    <Shell title={t('monitor.loyaltyCard')}>
      <WalletAccess />
    </Shell>
  )
}

function WalletAccess() {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  // The cookie supplies the wallet identity. Keep the result local to this page visit.
  const [card, setCard] = useState<CustomerCard>()
  const [error, setError] = useState<ApiError>()
  const [pending, setPending] = useState(false)
  const lock = useSubmissionLock()
  return (
    <>
      {card ? (
        <>
          <div className="grid justify-items-center gap-3 rounded-xl border border-border p-4 text-center">
            <h2 className="text-lg font-semibold" dir="auto">
              {translatedField(
                card.merchant_name,
                card.merchant_name_ar,
                card.merchant_name_en,
                language,
              )}
            </h2>
            <p>{t('monitor.cardBalance', { points: formatInteger(card.points, language) })}</p>
            {/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(card.qr_code_data_uri) && (
              <img src={card.qr_code_data_uri} alt={t('monitor.cardQr')} width={180} height={180} />
            )}
          </div>
          <WalletButtons merchant={card.merchant_slug} />
        </>
      ) : (
        <>
          {error?.info.status === 401 ? (
            <p role="alert" className="text-sm text-danger">
              {t('monitor.walletProofRequired')}
            </p>
          ) : (
            <FormFailure error={error} />
          )}
          <LoadingButton
            pending={pending}
            onClick={() =>
              void lock(async () => {
                setError(undefined)
                setPending(true)
                try {
                  setCard(await apiRequest<CustomerCard>(`${customerApi}/wallet-session`))
                } catch (failure) {
                  setError(normalizeApiError(failure))
                } finally {
                  setPending(false)
                }
              })
            }
          >
            {t('monitor.recoverAction')}
          </LoadingButton>
        </>
      )}
    </>
  )
}

export function RecoverWallet() {
  const { t } = useTranslation()
  const [token, setToken] = useState(
    () => new URLSearchParams(window.location.hash.slice(1)).get('token') ?? '',
  )
  const [consumed, setConsumed] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError>()
  const lock = useSubmissionLock()
  useEffect(() => {
    if (window.location.hash)
      window.history.replaceState(window.history.state, '', window.location.pathname)
  }, [])
  return (
    <Shell title={t('monitor.recover')}>
      {consumed ? (
        <Link className="font-semibold text-link underline" to="/wallet">
          {t('monitor.loyaltyCard')}
        </Link>
      ) : /^[A-Za-z0-9_-]{43}$/.test(token) ? (
        <>
          <FormFailure error={error} wait={0} />
          <LoadingButton
            pending={pending}
            onClick={() =>
              void lock(async () => {
                setPending(true)
                setError(undefined)
                try {
                  await apiRequest(`${customerApi}/recovery/consume`, {
                    method: 'POST',
                    data: { token },
                  })
                  setToken('')
                  setConsumed(true)
                } catch (failure) {
                  setError(normalizeApiError(failure))
                } finally {
                  setPending(false)
                }
              })
            }
          >
            {t('monitor.recoverAction')}
          </LoadingButton>
        </>
      ) : (
        <p>{t('monitor.recoverInvalid')}</p>
      )}
    </Shell>
  )
}

export function EnrollWallet() {
  const { t } = useTranslation()
  const { code = '' } = useParams()
  const query = useQuery<EnrollmentPage, ApiError>({
    queryKey: ['wallet-enrollment', code],
    enabled: /^[a-f0-9]{32}$/.test(code),
    queryFn: ({ signal }) => apiRequest(`${customerApi}/enroll/${code}`, { signal }),
  })
  return (
    <Shell title={t('monitor.enroll')}>
      {/^[a-f0-9]{32}$/.test(code) ? (
        <QuerySection query={query}>
          {(info) => <EnrollmentForm info={info} code={code} />}
        </QuerySection>
      ) : (
        <p>{t('feedback.notFoundDescription')}</p>
      )}
    </Shell>
  )
}

function EnrollmentForm({ info, code }: { info: EnrollmentPage; code: string }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const [accepted, setAccepted] = useState(false)
  const [error, setError] = useState<ApiError>()
  const [pending, setPending] = useState(false)
  const lock = useSubmissionLock()
  const form = useValidatedForm(
    z.object({
      full_name: z
        .string()
        .check(
          z.trim(),
          z.minLength(1, 'validation.required'),
          z.maxLength(200, 'validation.invalid'),
        ),
      phone: z
        .string()
        .check(
          z.trim(),
          z.minLength(1, 'validation.required'),
          z.maxLength(40, 'validation.invalid'),
        ),
    }),
    { full_name: '', phone: '' },
  )
  return (
    <>
      <h2 className="font-semibold">
        <bdi>
          {translatedField(
            info.merchant_name,
            info.merchant_name_ar,
            info.merchant_name_en,
            language,
          ) ?? info.merchant_name}
        </bdi>
      </h2>
      {accepted ? (
        <>
          <p>{t('monitor.enrollAccepted')}</p>
          <WalletAccess />
        </>
      ) : (
        <form
          className="grid gap-3"
          noValidate
          onSubmit={form.handleSubmit((draft) =>
            lock(async () => {
              setPending(true)
              setError(undefined)
              try {
                await apiRequest(`${customerApi}/enroll/${code}`, { method: 'POST', data: draft })
                form.reset()
                setAccepted(true)
              } catch (failure) {
                const issue = normalizeApiError(failure)
                if (!mapFieldErrors(issue, ['full_name', 'phone'], form.setError)) setError(issue)
              } finally {
                setPending(false)
              }
            }),
          )}
        >
          <TextField
            label={t('monitor.fullName')}
            field={form.register('full_name')}
            error={form.formState.errors.full_name?.message}
            required
            autoComplete="name"
          />
          <TextField
            label={t('monitor.phone')}
            field={form.register('phone')}
            error={form.formState.errors.phone?.message}
            required
            type="tel"
            inputMode="tel"
            autoComplete="tel"
            dir="ltr"
          />
          <LoadingButton type="submit" pending={pending}>
            {t('monitor.enrollAction')}
          </LoadingButton>
          <FormFailure error={error} wait={0} />
        </form>
      )}
    </>
  )
}

function WalletButtons({ merchant }: { merchant: string }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const [failed, setFailed] = useState(false)
  const [pending, setPending] = useState(false)
  const lock = useSubmissionLock()
  const capabilities = useQuery<Capabilities, ApiError>({
    queryKey: ['public-wallet-capabilities'],
    queryFn: ({ signal }) => apiRequest('/public/wallet/capabilities', { signal }),
  })
  const valid = /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(merchant)
  return (
    valid && (
      <QuerySection query={capabilities}>
        {(info) => (
          <>
            {!info.apple_available && !info.google_available && (
              <p>{t('monitor.walletUnavailable')}</p>
            )}
            <div className="flex flex-wrap items-start gap-2">
              {info.apple_available && (
                <form
                  method="post"
                  action={apiResourceUrl(`${customerApi}/apple-wallet/${merchant}`)}
                >
                  <WalletBadge
                    provider="apple"
                    language={language}
                    label={t('monitor.addApple')}
                    type="submit"
                  />
                </form>
              )}
              {info.google_available && (
                <WalletBadge
                  provider="google"
                  language={language}
                  label={t('monitor.addGoogle')}
                  disabled={pending}
                  onClick={() =>
                    void lock(async () => {
                      setFailed(false)
                      setPending(true)
                      try {
                        const { save_url } = await apiRequest<{ save_url: string }>(
                          `${customerApi}/google-wallet/${merchant}`,
                          { method: 'POST' },
                        )
                        const url = new URL(save_url)
                        if (
                          url.origin !== 'https://pay.google.com' ||
                          url.username ||
                          url.password ||
                          url.hash ||
                          url.search ||
                          !/^\/gp\/v\/save\/[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(
                            url.pathname,
                          )
                        )
                          throw Error('Invalid Wallet target')
                        window.location.assign(url.href)
                      } catch {
                        setFailed(true)
                      } finally {
                        setPending(false)
                      }
                    })
                  }
                />
              )}
            </div>
            {info.apple_available && (
              <p className="text-sm text-muted-foreground">{t('monitor.appleDevice')}</p>
            )}
            {pending && <p role="status">{t('feedback.loading')}</p>}
            {failed && <p role="alert">{t('monitor.walletFailure')}</p>}
          </>
        )}
      </QuerySection>
    )
  )
}

function WalletBadge({
  provider,
  language,
  label,
  type = 'button',
  disabled,
  onClick,
}: {
  provider: 'apple' | 'google'
  language: 'ar' | 'en'
  label: string
  type?: 'button' | 'submit'
  disabled?: boolean
  onClick?: () => void
}) {
  return (
    <button
      type={type}
      disabled={disabled}
      aria-busy={disabled}
      aria-label={label}
      onClick={onClick}
      className="inline-flex min-h-12 cursor-pointer items-center rounded-xl p-2 disabled:cursor-wait"
    >
      <img src={badges[provider][language]} className="h-12 w-auto max-w-full" alt="" />
    </button>
  )
}
