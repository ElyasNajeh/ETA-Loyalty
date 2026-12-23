import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FormField } from '@/components/shared/form-field'
import { LoadingButton } from '@/components/shared/loading-button'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { useSession } from './context'
import type { EmailChangeSent } from './contracts'
import { FormFailure } from './form-controls'
import { useRetrySeconds } from './use-retry-seconds'

export type EmailProof = { id: string; email: string; expiresAt: number }

function numericCode(value: string) {
  return value
    .replace(/[٠-٩۰-۹]/g, (digit) => {
      const point = digit.charCodeAt(0)
      return String(point - (point < 0x06f0 ? 0x0660 : 0x06f0))
    })
    .replace(/[^0-9]/g, '')
    .slice(0, 6)
}

export function EmailVerification({
  email,
  proof,
  validate,
  onChallenge,
  onVerified,
}: {
  email: string
  proof?: EmailProof
  validate: () => Promise<boolean>
  onChallenge: (id: string) => void
  onVerified: (proof: EmailProof) => void
}) {
  const { t, i18n } = useTranslation()
  const session = useSession()
  const id = useId()
  const input = useRef<HTMLInputElement>(null)
  const operation = useRef<AbortController | null>(null)
  const [challenge, setChallenge] = useState<EmailChangeSent>()
  const [code, setCode] = useState('')
  const [pending, setPending] = useState<'send' | 'verify'>()
  const [error, setError] = useState<ApiError>()
  const resend = useRetrySeconds(challenge ? Date.parse(challenge.resend_at) : undefined)
  const remaining = useRetrySeconds(challenge ? Date.parse(challenge.expires_at) : undefined)
  const retry = useRetrySeconds(error?.info.retryAt)

  useEffect(() => () => operation.current?.abort(), [])
  useEffect(() => {
    if (challenge) input.current?.focus()
  }, [challenge])

  async function run(action: 'send' | 'verify') {
    if (
      operation.current ||
      retry > 0 ||
      (action === 'send' && resend > 0) ||
      (action === 'verify' && (!challenge || remaining === 0 || !/^\d{6}$/.test(code)))
    )
      return
    const controller = new AbortController()
    operation.current = controller
    setPending(action)
    setError(undefined)
    try {
      if (action === 'send') {
        if (!(await validate()) || controller.signal.aborted) return
        const next = await session.sendEmailCode(
          { email, language: i18n.resolvedLanguage === 'ar' ? 'ar' : 'en' },
          controller.signal,
        )
        if (controller.signal.aborted) return
        onChallenge(next.challenge_id)
        setChallenge(next)
        setCode('')
      } else if (challenge && /^\d{6}$/.test(code)) {
        const result = await session.verifyEmailCode(
          { email, challenge_id: challenge.challenge_id, code },
          controller.signal,
        )
        if (controller.signal.aborted) return
        setCode('')
        onVerified({ id: challenge.challenge_id, email, expiresAt: Date.parse(result.expires_at) })
      }
    } catch (failure) {
      const issue = normalizeApiError(failure)
      if (!controller.signal.aborted && issue.kind !== 'cancelled') {
        if (
          issue.info.code === 'EMAIL_VERIFICATION_REQUIRED' ||
          issue.info.code === 'EMAIL_CODE_LOCKED'
        )
          setChallenge(undefined)
        setError(issue)
      }
    } finally {
      if (!controller.signal.aborted) setPending(undefined)
      operation.current = null
    }
  }

  return (
    <section
      className="grid gap-3 rounded-lg border border-border p-3"
      aria-label={t('auth.emailVerification.title')}
    >
      <p
        className={proof ? 'text-sm font-semibold text-success' : 'text-sm text-muted-foreground'}
        role="status"
      >
        {t(
          proof
            ? 'auth.emailVerification.verified'
            : challenge?.delivery === 'uncertain'
              ? 'auth.emailVerification.uncertain'
              : challenge
                ? 'auth.emailVerification.sent'
                : 'auth.emailVerification.help',
        )}
      </p>
      {!proof && (
        <>
          {challenge && remaining > 0 && (
            <div className="grid gap-2 sm:grid-cols-[minmax(0,14rem)_auto] sm:items-start">
              <FormField id={id} label={t('auth.emailVerification.code')} required>
                <input
                  ref={input}
                  id={id}
                  required
                  autoComplete="one-time-code"
                  inputMode="numeric"
                  dir="ltr"
                  className="auth-input"
                  value={code}
                  onChange={(event) => setCode(numericCode(event.currentTarget.value))}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      event.preventDefault()
                      void run('verify')
                    }
                  }}
                />
              </FormField>
              <LoadingButton
                className="justify-self-start sm:mt-6"
                pending={pending === 'verify'}
                disabled={Boolean(pending) || retry > 0 || !/^\d{6}$/.test(code)}
                onClick={() => void run('verify')}
              >
                {t('auth.emailVerification.verify')}
              </LoadingButton>
            </div>
          )}
          {challenge && remaining === 0 && (
            <p className="text-sm text-muted-foreground">{t('auth.emailVerification.expired')}</p>
          )}
          <LoadingButton
            variant="outline"
            className="justify-self-start"
            pending={pending === 'send'}
            disabled={Boolean(pending) || resend > 0 || retry > 0}
            onClick={() => void run('send')}
          >
            {resend > 0
              ? t('auth.emailVerification.resendIn', { seconds: resend })
              : t(challenge ? 'auth.emailVerification.resend' : 'auth.emailVerification.send')}
          </LoadingButton>
          <FormFailure error={error} wait={retry} />
        </>
      )}
    </section>
  )
}
