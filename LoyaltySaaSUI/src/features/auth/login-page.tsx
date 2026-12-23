import { ArrowRight, Gift, KeyRound, Star, UserRound } from 'lucide-react'
import { lazy, Suspense, useEffect, useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AppearanceControls } from '@/components/shared/appearance-controls'
import { EtaMark } from '@/components/shared/eta-mark'
import { FormField } from '@/components/shared/form-field'
import { LoadingButton } from '@/components/shared/loading-button'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { useAuth, useSession } from './context'
import { FormFailure, PasswordInput } from './form-controls'
import { loginSchema } from './schemas'
import { useRetrySeconds } from './use-retry-seconds'

const Notifications = lazy(() => import('@/components/shared/notifications'))

export function Component() {
  const { t } = useTranslation()
  const state = useAuth()
  const session = useSession()
  const id = useId()
  const [error, setError] = useState<ApiError>()
  const wait = useRetrySeconds(error?.info.retryAt)
  const lock = useSubmissionLock()
  const {
    register,
    handleSubmit,
    setError: fieldError,
    formState,
  } = useValidatedForm(loginSchema, { username: '', password: '' })
  useEffect(() => {
    document.title = `${t('auth.signIn')} · ${t('brand.name')}`
  }, [t])
  const notice = state.status === 'guest' ? state.notice : undefined

  async function submit(input: Parameters<typeof session.login>[0]) {
    if (wait) return
    await lock(async () => {
      setError(undefined)
      try {
        await session.login(input)
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        mapFieldErrors(issue, ['username', 'password'], fieldError)
        setError(issue)
      }
    })
  }

  return (
    <div className="login-page">
      {notice && notice !== 'expired' && (
        <Suspense fallback={null}>
          <Notifications message={t(`auth.notice.${notice}`)} />
        </Suspense>
      )}
      <a href="#main" className="skip-link">
        {t('navigation.skip')}
      </a>
      <header className="login-top">
        <bdi className="text-lg font-extrabold">{t('brand.name')}</bdi>
        <AppearanceControls />
      </header>
      <main id="main" tabIndex={-1} className="login-grid">
        <aside className="login-brand" aria-label={t('brand.name')}>
          <EtaMark />
          <div className="loyalty-illustration" aria-hidden="true">
            <div className="loyalty-card">
              <span className="loyalty-card-line" />
              <div className="loyalty-stamps">
                <Star />
                <Star />
                <Star />
                <Gift />
              </div>
            </div>
          </div>
          <p className="login-brand-title">{t('auth.staffAccess')}</p>
        </aside>
        <section className="login-form">
          <span className="section-icon mb-4">
            <KeyRound className="size-5" aria-hidden="true" />
          </span>
          <h1>{t('auth.signIn')}</h1>
          <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
            {t('auth.loginDescription')}
          </p>
          <form noValidate onSubmit={handleSubmit(submit)} className="mt-6 grid gap-4">
            <FormField
              id={`${id}-username`}
              label={t('auth.username')}
              required
              error={formState.errors.username?.message}
            >
              <div className="relative">
                <UserRound
                  className="pointer-events-none absolute start-3 top-3.5 size-5 text-muted-foreground"
                  aria-hidden="true"
                />
                <input
                  {...register('username')}
                  id={`${id}-username`}
                  className="auth-input username-input"
                  type="text"
                  dir="auto"
                  autoComplete="username"
                  spellCheck={false}
                  autoCapitalize="none"
                  required
                  aria-invalid={Boolean(formState.errors.username) || undefined}
                  aria-describedby={formState.errors.username ? `${id}-username-error` : undefined}
                />
              </div>
            </FormField>
            <FormField
              id={`${id}-password`}
              label={t('auth.password')}
              required
              error={formState.errors.password?.message}
            >
              <PasswordInput
                {...register('password')}
                id={`${id}-password`}
                autoComplete="current-password"
                required
                aria-invalid={Boolean(formState.errors.password) || undefined}
                aria-describedby={formState.errors.password ? `${id}-password-error` : undefined}
              />
            </FormField>
            <div className="grid gap-2">
              <LoadingButton
                type="submit"
                className="w-full"
                pending={formState.isSubmitting}
                disabled={wait > 0}
              >
                {t('auth.signIn')}
                <ArrowRight className="size-4 rtl:rotate-180" aria-hidden="true" />
              </LoadingButton>
              {notice === 'expired' && !error && (
                <p className="text-sm text-muted-foreground" role="status">
                  {t('auth.notice.expired')}
                </p>
              )}
              <FormFailure error={error} wait={wait} />
            </div>
          </form>
        </section>
      </main>
    </div>
  )
}
