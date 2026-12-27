import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { FormField } from '@/components/shared/form-field'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { useIdentity, useSession } from './context'
import type { ProfileInput } from './contracts'
import { EmailVerification, type EmailProof } from './email-verification'
import { FormFailure, PasswordInput } from './form-controls'
import { profileSchema } from './profile-schema'
import { useRetrySeconds } from './use-retry-seconds'

const profileFields = [
  ['full_name', 'fullName', 'name'],
  ['username', 'username', 'username'],
  ['email', 'email', 'email'],
] as const
const fieldCodes = {
  INCORRECT_CURRENT_PASSWORD: 'current_password',
  USERNAME_IN_USE: 'username',
  EMAIL_IN_USE: 'email',
} as const
const normalizeEmail = (value: string) => value.trim().normalize('NFC').toLowerCase()

export function ProfileForm({ onDraft }: { onDraft: (dirty: boolean) => void }) {
  const { t } = useTranslation()
  const identity = useIdentity()
  const session = useSession()
  const id = useId()
  const edit = useRef<HTMLButtonElement>(null)
  const restoreFocus = useRef(false)
  const [editing, setEditing] = useState(false)
  const [cancel, setCancel] = useState(false)
  const [error, setError] = useState<ApiError>()
  const [proof, setProof] = useState<EmailProof>()
  const challenge = useRef<string | undefined>(undefined)
  const proofRemaining = useRetrySeconds(proof?.expiresAt)
  const wait = useRetrySeconds(error?.info.retryAt)
  const lock = useSubmissionLock()
  const original = {
    full_name: identity.full_name,
    username: identity.username,
    email: identity.email,
    current_password: '',
  }
  const form = useValidatedForm(profileSchema, original)
  const { errors, isDirty, isSubmitting } = form.formState
  const values = form.watch()
  const email = normalizeEmail(values.email)
  const emailChanged = email !== normalizeEmail(identity.email)
  const verified = proof?.email === email && proofRemaining > 0 ? proof : undefined
  const ready = !emailChanged || Boolean(verified)
  const changed =
    values.full_name.trim().normalize('NFC') !== identity.full_name ||
    values.username.trim().normalize('NFC').toLowerCase() !== identity.username ||
    emailChanged
  useEffect(() => onDraft(editing && isDirty), [editing, isDirty, onDraft])
  useEffect(() => {
    if (verified) form.setFocus('current_password')
  }, [form, verified])
  useEffect(() => {
    if (!editing && restoreFocus.current) {
      edit.current?.focus()
      restoreFocus.current = false
    }
  }, [editing])

  function discardVerification() {
    const reference = challenge.current
    challenge.current = undefined
    setProof(undefined)
    if (reference) void session.cancelEmailCode(reference).catch(() => undefined)
  }

  function close() {
    restoreFocus.current = true
    setCancel(false)
    setError(undefined)
    discardVerification()
    form.reset(original)
    setEditing(false)
  }

  async function save(data: ProfileInput) {
    if (!changed || wait || !ready) return
    await lock(async () => {
      setError(undefined)
      try {
        await session.updateProfile({
          ...data,
          ...(verified && { email_verification_id: verified.id }),
        })
        challenge.current = undefined
        close()
        toast.success(t('auth.profileUpdated'))
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        if (issue.info.code === 'EMAIL_VERIFICATION_REQUIRED') setProof(undefined)
        const match = Object.entries(fieldCodes).find(([code]) => code === issue.info.code)
        if (match) form.setError(match[1], { message: issue.messageKey }, { shouldFocus: true })
        else if (
          !mapFieldErrors(
            issue,
            ['full_name', 'username', 'email', 'current_password'],
            form.setError,
          )
        )
          setError(issue)
      }
    })
  }

  if (!editing)
    return (
      <>
        <dl className="mt-4 grid gap-4 sm:grid-cols-2">
          {profileFields.map(([field, label]) => (
            <div key={field} className="min-w-0">
              <dt className="text-xs font-semibold text-muted-foreground">{t(`auth.${label}`)}</dt>
              <dd className="wrap-anywhere">
                <bdi>{identity[field]}</bdi>
              </dd>
            </div>
          ))}
        </dl>
        <Button
          ref={edit}
          variant="outline"
          className="mt-4"
          onClick={() => {
            form.reset(original)
            setEditing(true)
          }}
        >
          {t('auth.editProfile')}
        </Button>
      </>
    )

  return (
    <form
      noValidate
      className="mt-4 grid max-w-2xl gap-4"
      onSubmit={(event) => {
        if (ready) void form.handleSubmit(save)(event)
        else event.preventDefault()
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {profileFields.map(([field, label, autoComplete]) => {
          const binding = form.register(field)
          return (
            <TextField
              key={field}
              label={t(`auth.${label}`)}
              field={
                field === 'email'
                  ? {
                      ...binding,
                      onChange: (event) => {
                        if (normalizeEmail(String(event.target.value)) !== email)
                          discardVerification()
                        return binding.onChange(event)
                      },
                    }
                  : binding
              }
              readOnly={identity.role === 'EMPLOYEE' && field === 'username'}
              required
              error={errors[field]?.message}
              autoComplete={autoComplete}
              type={field === 'email' ? 'email' : 'text'}
            />
          )
        })}
      </div>
      {emailChanged && (
        <EmailVerification
          key={email}
          email={email}
          proof={verified}
          validate={() => form.trigger('email', { shouldFocus: true })}
          onChallenge={(id) => {
            challenge.current = id
          }}
          onVerified={setProof}
        />
      )}
      {ready && (
        <div className="grid gap-2 sm:max-w-xs">
          <p className="text-sm text-muted-foreground">{t('auth.profilePasswordHelp')}</p>
          <FormField
            id={id}
            label={t('auth.field.current_password')}
            required
            error={errors.current_password?.message}
          >
            <PasswordInput
              {...form.register('current_password')}
              id={id}
              autoComplete="current-password"
              required
              aria-invalid={Boolean(errors.current_password) || undefined}
              aria-describedby={errors.current_password ? `${id}-error` : undefined}
            />
          </FormField>
        </div>
      )}
      <FormFailure error={error} wait={wait} />
      <div className="flex flex-wrap gap-2">
        <LoadingButton
          type="submit"
          pending={isSubmitting}
          disabled={!changed || !ready || wait > 0}
        >
          {t('actions.save')}
        </LoadingButton>
        <Button
          variant="outline"
          disabled={isSubmitting}
          onClick={() => (isDirty ? setCancel(true) : close())}
        >
          {t('actions.cancel')}
        </Button>
      </div>
      <ConfirmDialog
        open={cancel}
        title={t('auth.discardTitle')}
        description={t('auth.discardDescription')}
        confirmLabel={t('auth.discard')}
        onConfirm={close}
        onCancel={() => setCancel(false)}
      />
    </form>
  )
}
