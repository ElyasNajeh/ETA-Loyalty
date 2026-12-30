import { VoucherValue } from '@/components/shared/voucher-value'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Controller } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import * as z from 'zod/mini'
import { EtaMark } from '@/components/shared/eta-mark'
import { LanguageSwitcher } from '@/components/shared/language-switcher'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { FormFailure } from '@/features/auth/form-controls'
import { Button } from '@/components/ui/button'
import { translatedField } from '@/features/merchants/data-format'
import { RewardCard } from '@/features/merchant-workspace/reward-catalog'
import { usePreferences } from '@/features/preferences/context'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { apiRequest } from '@/lib/api/client'
import { isApiPath, apiResourceUrl } from '@/lib/api/config'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { businessTimeZone, formatInteger } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { StampProgress } from './stamp-progress'
import { CardCode } from './card-code'
import { BirthdayField } from './birthday-field'
import { ProgramInfo } from './program-info'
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
  function updatePage(key: string, page: number) {
    setParams((previous) => {
      const next = new URLSearchParams(previous)
      next.set(key, String(page))
      return next
    })
  }
  const branchPage = Number(params.get('branches'))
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
    <Shell title={t('monitor.loyaltyProgram')}>
      {valid && (
        <ProgramInfo
          slug={slug}
          language={language}
          page={
            Number.isSafeInteger(branchPage) && branchPage > 0 && branchPage <= 10000
              ? branchPage
              : 1
          }
          onPage={(page) => updatePage('branches', page)}
        />
      )}
      {valid && <h2 className="text-lg font-semibold">{t('monitor.rewards')}</h2>}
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
                          {t(
                            reward.program_type === 'STAMPS'
                              ? 'monitor.stampsRequired'
                              : 'monitor.pointsRequired',
                            {
                              points: formatInteger(reward.points_required, language),
                            },
                          )}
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
                    onClick={() => updatePage('page', page - 1)}
                  >
                    {t('monitor.previous')}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={page >= data.total_pages}
                    onClick={() => updatePage('page', page + 1)}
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
        <div className="flex items-center gap-2.5">
          <span className="grid size-12 shrink-0 place-items-center rounded-xl bg-muted">
            <EtaMark />
          </span>
          <bdi className="font-bold">{t('brand.name')}</bdi>
        </div>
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

function WalletAccess({ enrolled = false }: { enrolled?: boolean }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const view = useId()
  const cache = useQueryClient()
  const [opened, setOpened] = useState(false)
  const [withdrawn, setWithdrawn] = useState(false)
  // Proof cookies supply identity. Use a per-visit query and discard it when the view unmounts.
  const query = useQuery<CustomerCard, ApiError>({
    queryKey: ['private-wallet-card', view],
    queryFn: ({ signal }) => apiRequest(`${customerApi}/wallet-session`, { signal }),
    enabled: opened,
    gcTime: 0,
    staleTime: 0,
    retry: false,
    refetchOnWindowFocus: true,
  })
  const error = query.error ?? undefined
  const card = error?.info.status === 401 || error?.info.status === 403 ? undefined : query.data
  return (
    <>
      {card ? (
        <>
          <div
            className="grid min-w-0 justify-items-center gap-3 rounded-xl border border-border p-4 text-center"
            style={{
              backgroundColor: card.appearance?.background_color,
              color: card.appearance?.foreground_color,
            }}
          >
            {card.appearance?.has_logo && (
              <img
                className="size-14 object-contain"
                src={apiResourceUrl(`${customerApi}/wallet-session/design/logo`)}
                alt=""
              />
            )}
            {card.appearance?.has_strip && (
              <img
                className="aspect-[3/1] w-full rounded-md object-cover"
                src={apiResourceUrl(`${customerApi}/wallet-session/design/strip`)}
                alt=""
              />
            )}
            <h2 className="text-lg font-semibold" dir="auto">
              {card.appearance
                ? translatedField(
                    card.appearance.title,
                    card.appearance.title_ar,
                    card.appearance.title_en,
                    language,
                  )
                : translatedField(
                    card.merchant_name,
                    card.merchant_name_ar,
                    card.merchant_name_en,
                    language,
                  )}
            </h2>
            {card.program_type === 'STAMPS' ? (
              <StampProgress
                balance={BigInt(card.points)}
                language={language}
                style={card.appearance?.stamp_style}
                image={
                  card.appearance?.has_stamp_image
                    ? apiResourceUrl(`${customerApi}/wallet-session/design/stamp`)
                    : undefined
                }
              />
            ) : (
              <p>{t('monitor.cardBalance', { points: formatInteger(card.points, language) })}</p>
            )}
            {/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(card.qr_code_data_uri) && (
              <img src={card.qr_code_data_uri} alt={t('monitor.cardQr')} width={180} height={180} />
            )}
            <VoucherValue value={card.voucher_balance} language={language} />
            <CardCode code={card.loyalty_code} />
          </div>
          <WalletButtons merchant={card.merchant_slug} />
          {card.merchant_slug && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(card.merchant_slug) && (
            <Link
              to={`/rewards/${card.merchant_slug}`}
              className="text-sm font-semibold underline underline-offset-4"
            >
              {t('monitor.programAndRewards')}
            </Link>
          )}
          <PrivateRewards appearance={card.appearance} />
          {card.promotional_consent && (
            <ConsentWithdrawal
              onWithdrawn={() => {
                cache.setQueryData(['private-wallet-card', view], {
                  ...card,
                  promotional_consent: false,
                })
                setWithdrawn(true)
              }}
            />
          )}
          {withdrawn && (
            <p role="status" className="text-sm">
              {t('monitor.promotionsWithdrawn')}
            </p>
          )}
        </>
      ) : (
        <>
          {error?.info.status === 401 ? (
            <p role="alert" className="text-sm text-danger">
              {t(enrolled ? 'monitor.enrollmentRecovery' : 'monitor.walletProofRequired')}
            </p>
          ) : (
            <FormFailure error={error} />
          )}
          <LoadingButton
            pending={query.isFetching}
            onClick={() => {
              if (opened) void query.refetch({ cancelRefetch: false })
              else setOpened(true)
            }}
          >
            {t('monitor.recoverAction')}
          </LoadingButton>
        </>
      )}
    </>
  )
}

function PrivateRewards({ appearance }: { appearance?: CustomerCard['appearance'] }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const view = useId()
  const [open, setOpen] = useState(false)
  const [page, setPage] = useState(1)
  const query = useQuery<components['schemas']['CustomerRewards'], ApiError>({
    queryKey: ['private-wallet-rewards', view, page],
    queryFn: ({ signal }) =>
      apiRequest(`${customerApi}/wallet-session/rewards`, { signal, params: { page } }),
    enabled: open,
    gcTime: 0,
    retry: false,
  })
  return (
    <section className="grid gap-3 border-t border-border pt-3">
      <Button
        variant="outline"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="justify-self-start"
      >
        {t('monitor.rewards')}
      </Button>
      {open && (
        <QuerySection query={query}>
          {(data) => (
            <>
              <p className="text-sm">
                {t(
                  data.program_type === 'STAMPS'
                    ? 'monitor.redeemableStamps'
                    : 'monitor.redeemablePoints',
                  {
                    points: formatInteger(data.redeemable_balance, language),
                  },
                )}
              </p>
              {data.rewards.items.length ? (
                <ul className="grid gap-3">
                  {data.rewards.items.map((reward) => {
                    const path = reward.image_url?.startsWith('/api/v1/public/merchants/')
                      ? reward.image_url.slice('/api/v1'.length)
                      : undefined
                    const required = BigInt(reward.points_required)
                    const balance = BigInt(data.redeemable_balance)
                    const percent = Number(
                      ((reward.eligible ? required : balance) * 100n) / required,
                    )
                    return (
                      <li key={reward.id} className="grid gap-2">
                        <RewardCard
                          name={
                            translatedField(
                              reward.name,
                              reward.name_ar,
                              reward.name_en,
                              language,
                            ) ?? reward.name
                          }
                          description={translatedField(
                            reward.description,
                            reward.description_ar,
                            reward.description_en,
                            language,
                          )}
                          points={reward.points_required}
                          voucher={
                            reward.maximum_voucher_amount != null
                              ? { value: reward.reward_value, currency: reward.currency }
                              : undefined
                          }
                          unit={reward.program_type}
                          language={language}
                          image={path && isApiPath(path) ? apiResourceUrl(path) : undefined}
                          status={
                            <span>
                              {t(
                                reward.eligible
                                  ? 'monitor.rewardEligible'
                                  : reward.program_type === 'STAMPS'
                                    ? 'monitor.stampsRemaining'
                                    : 'monitor.rewardRemaining',
                                {
                                  points: formatInteger(reward.remaining_points, language),
                                  count: Number(reward.remaining_points),
                                },
                              )}
                            </span>
                          }
                        />
                        {reward.program_type === 'STAMPS' && reward.eligible && (
                          <p className="text-sm">
                            {t('monitor.stampsAfterReward', {
                              points: formatInteger(balance - required, language),
                            })}
                          </p>
                        )}
                        {reward.program_type === 'STAMPS' ? (
                          <StampProgress
                            balance={balance}
                            threshold={required}
                            language={language}
                            style={appearance?.stamp_style}
                            image={
                              appearance?.has_stamp_image
                                ? apiResourceUrl(`${customerApi}/wallet-session/design/stamp`)
                                : undefined
                            }
                          />
                        ) : reward.maximum_voucher_amount == null ? (
                          <progress
                            className="h-2 w-full accent-primary"
                            max={100}
                            value={percent}
                            aria-label={t('monitor.rewardProgress', { reward: reward.name })}
                          />
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              ) : (
                <p>{t('monitor.noRewards')}</p>
              )}
              {data.rewards.total_pages > 1 && (
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" onClick={() => setPage(page - 1)} disabled={page <= 1}>
                    {t('monitor.previous')}
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() => setPage(page + 1)}
                    disabled={page >= data.rewards.total_pages}
                  >
                    {t('monitor.next')}
                  </Button>
                </div>
              )}
              <p className="text-sm text-muted-foreground">{t('monitor.rewardAskStaff')}</p>
            </>
          )}
        </QuerySection>
      )}
    </section>
  )
}

function ConsentWithdrawal({ onWithdrawn }: { onWithdrawn: () => void }) {
  const { t } = useTranslation()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError>()
  const lock = useSubmissionLock()
  return (
    <div className="grid justify-items-start gap-2 border-t border-border pt-3">
      <FormFailure error={error} />
      <LoadingButton
        variant="ghost"
        pending={pending}
        onClick={() =>
          void lock(async () => {
            setPending(true)
            setError(undefined)
            try {
              await apiRequest(`${customerApi}/wallet-session/promotional-consent`, {
                method: 'DELETE',
              })
              onWithdrawn()
            } catch (failure) {
              setError(normalizeApiError(failure))
            } finally {
              setPending(false)
            }
          })
        }
      >
        {t('monitor.withdrawPromotions')}
      </LoadingButton>
    </div>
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
  const [logoFailed, setLogoFailed] = useState(false)
  const lock = useSubmissionLock()
  const today = new Intl.DateTimeFormat('sv-SE', {
    timeZone: businessTimeZone,
    dateStyle: 'short',
  }).format(new Date())
  const form = useValidatedForm(
    z.object({
      full_name: z
        .string()
        .check(
          z.trim(),
          z.minLength(1, 'validation.required'),
          z.maxLength(200, 'validation.invalid'),
        ),
      phone: z.string().check(
        z.trim(),
        z.minLength(1, 'validation.required'),
        z.maxLength(48, 'monitor.phoneFormat'),
        z.refine(
          (phone) =>
            /^\+?\p{Nd}[\p{Nd} ().-]*$/u.test(phone) &&
            /^(?:\+|00)?\p{Nd}{7,15}$/u.test(phone.replace(/[ ().-]/g, '')),
          'monitor.phoneFormat',
        ),
      ),
      date_of_birth: z.union(
        [
          z.literal(''),
          z.iso
            .date({ error: 'monitor.birthDateInvalid' })
            .check(
              z.refine(
                (value) => value >= '0001-01-01' && value <= today,
                'monitor.birthDateInvalid',
              ),
            ),
        ],
        'monitor.birthDateInvalid',
      ),
      promotional_consent: z.boolean(),
    }),
    { full_name: '', phone: '', date_of_birth: '', promotional_consent: false },
  )
  return (
    <>
      <div className="flex min-w-0 items-center gap-3 border-b border-border pb-4">
        {info.has_merchant_logo && !logoFailed && (
          <img
            className="size-12 shrink-0 rounded-lg object-contain"
            src={apiResourceUrl(`${customerApi}/enroll/${code}/logo`)}
            alt=""
            onError={() => setLogoFailed(true)}
          />
        )}
        <div className="min-w-0">
          <h2 className="text-lg font-semibold wrap-anywhere">
            <bdi>
              {translatedField(
                info.merchant_name,
                info.merchant_name_ar,
                info.merchant_name_en,
                language,
              ) ?? info.merchant_name}
            </bdi>
          </h2>
          <p className="text-sm text-muted-foreground wrap-anywhere">
            <bdi>
              {translatedField(
                info.branch_name,
                info.branch_name_ar,
                info.branch_name_en,
                language,
              )}
            </bdi>
          </p>
        </div>
      </div>
      {accepted ? (
        <>
          <p>{t('monitor.enrollAccepted')}</p>
          <WalletAccess enrolled />
        </>
      ) : (
        <form
          className="grid min-w-0 grid-cols-1 gap-3"
          noValidate
          onSubmit={form.handleSubmit((draft) =>
            lock(async () => {
              setPending(true)
              setError(undefined)
              try {
                const data: components['schemas']['EnrollmentInput'] = {
                  ...draft,
                  date_of_birth: draft.date_of_birth || undefined,
                  consent_language: language,
                  consent_version: info.consent_version,
                }
                await apiRequest(`${customerApi}/enroll/${code}`, { method: 'POST', data })
                form.reset()
                setAccepted(true)
              } catch (failure) {
                const issue = normalizeApiError(failure)
                if (!mapFieldErrors(issue, ['full_name', 'phone', 'date_of_birth'], form.setError))
                  setError(issue)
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
          <Controller
            name="date_of_birth"
            control={form.control}
            render={({ field, fieldState }) => (
              <BirthdayField field={field} error={fieldState.error?.message} />
            )}
          />
          <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg bg-muted/50 p-3 text-sm">
            <input
              className="mt-1 size-4 shrink-0 accent-primary"
              type="checkbox"
              {...form.register('promotional_consent')}
            />
            <span>
              {t('monitor.promotionalConsent')}
              <span className="mt-1 block text-xs text-muted-foreground">
                {t('monitor.optionalPromotions')}
              </span>
            </span>
          </label>
          <LoadingButton type="submit" pending={pending}>
            {t('monitor.enrollAction')}
          </LoadingButton>
          <FormFailure error={error} wait={0} />
        </form>
      )}
    </>
  )
}

type WalletPlatform = 'apple' | 'google'

function deviceWallet(): WalletPlatform | '' {
  if (/Android/i.test(navigator.userAgent)) return 'google'
  if (
    /iPhone|iPad|iPod/i.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
  )
    return 'apple'
  return ''
}

type WalletFeedback =
  | 'monitor.walletPreparing'
  | 'monitor.walletClassUnavailable'
  | 'monitor.walletProofRequired'
  | 'monitor.walletTemporarilyUnavailable'
  | 'monitor.walletFailure'
  | 'api.rateLimit'

function walletFeedback(failure: unknown): WalletFeedback {
  const error = normalizeApiError(failure)
  if (error.info.code === 'GOOGLE_CLASS_REVIEW_REQUIRED') return 'monitor.walletPreparing'
  if (error.info.code === 'GOOGLE_CLASS_REJECTED') return 'monitor.walletClassUnavailable'
  if (error.info.status === 401) return 'monitor.walletProofRequired'
  if (error.info.status === 429) return 'api.rateLimit'
  if (error.info.status === 503 || error.kind === 'timeout' || error.kind === 'network')
    return 'monitor.walletTemporarilyUnavailable'
  return 'monitor.walletFailure'
}

function WalletButtons({ merchant }: { merchant: string }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const [platform, setPlatform] = useState(deviceWallet)
  const [failed, setFailed] = useState<WalletFeedback>()
  const [pending, setPending] = useState(false)
  const currentRequest = useRef<AbortController | undefined>(undefined)
  useEffect(() => () => currentRequest.current?.abort(), [])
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
            {info.apple_available || info.google_available ? (
              <label className="grid min-w-0 gap-1 text-sm font-semibold">
                {t('monitor.walletDevice')}
                <select
                  className="auth-input"
                  value={platform}
                  disabled={pending}
                  onChange={(event) => {
                    const selected = event.currentTarget.value
                    setPlatform(selected === 'apple' || selected === 'google' ? selected : '')
                    setFailed(undefined)
                  }}
                >
                  <option value="">{t('monitor.chooseDevice')}</option>
                  <option value="apple">{t('monitor.iphone')}</option>
                  <option value="google">{t('monitor.android')}</option>
                </select>
              </label>
            ) : null}
            {((!info.apple_available && !info.google_available) ||
              (platform === 'apple' && !info.apple_available) ||
              (platform === 'google' && !info.google_available)) && (
              <p>{t('monitor.walletUnavailable')}</p>
            )}
            <div className="flex flex-wrap items-start gap-2">
              {platform === 'apple' && info.apple_available && (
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
              {platform === 'google' && info.google_available && (
                <WalletBadge
                  provider="google"
                  language={language}
                  label={t('monitor.addGoogle')}
                  disabled={pending}
                  onClick={() =>
                    void lock(async () => {
                      setFailed(undefined)
                      setPending(true)
                      const request = new AbortController()
                      currentRequest.current = request
                      try {
                        const { save_url } = await apiRequest<{ save_url: string }>(
                          `${customerApi}/google-wallet/${merchant}`,
                          { method: 'POST', signal: request.signal },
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
                        if (!request.signal.aborted) window.location.assign(url.href)
                      } catch (failure) {
                        if (!request.signal.aborted) {
                          setFailed(walletFeedback(failure))
                        }
                      } finally {
                        if (!request.signal.aborted) setPending(false)
                        currentRequest.current = undefined
                      }
                    })
                  }
                />
              )}
            </div>
            {platform === 'apple' && info.apple_available && (
              <p className="text-sm text-muted-foreground">{t('monitor.appleDevice')}</p>
            )}
            {pending && <p role="status">{t('feedback.loading')}</p>}
            {failed && <p role="alert">{t(failed)}</p>}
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
