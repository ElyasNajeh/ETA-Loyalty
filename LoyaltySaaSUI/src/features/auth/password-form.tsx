import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router'
import { FormField } from '@/components/shared/form-field'
import { LoadingButton } from '@/components/shared/loading-button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { useSession } from './context'
import type { PasswordInput as Values } from './contracts'
import { FormFailure, PasswordInput } from './form-controls'
import { passwordSchema } from './schemas'
import { useRetrySeconds } from './use-retry-seconds'

const fields = ['current_password', 'new_password', 'password_confirmation'] as const

export function PasswordForm({ onDraft }: { onDraft: (dirty: boolean) => void }) {
  const { t } = useTranslation()
  const session = useSession()
  const id = useId()
  const submitButton = useRef<HTMLButtonElement>(null)
  const form = useValidatedForm(passwordSchema, {
    current_password: '',
    new_password: '',
    password_confirmation: '',
  })
  const { errors, isSubmitting, isDirty } = form.formState
  useEffect(() => onDraft(isDirty), [isDirty, onDraft])
  const section = useRef<HTMLElement>(null)
  const location = useLocation()
  useEffect(() => {
    if (location.hash === '#change-password') section.current?.focus()
  }, [location.hash, location.key])
  const [confirm, setConfirm] = useState(false)
  const [error, setError] = useState<ApiError>()
  const wait = useRetrySeconds(error?.info.retryAt)
  const lock = useSubmissionLock()

  async function save(data: Values) {
    if (wait) return
    await lock(async () => {
      setError(undefined)
      try {
        await session.changePassword(data)
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        if (issue.info.code === 'INCORRECT_CURRENT_PASSWORD') {
          form.setError('current_password', { message: issue.messageKey }, { shouldFocus: true })
        } else if (!mapFieldErrors(issue, fields, form.setError)) setError(issue)
      }
    })
  }

  function cancelConfirmation() {
    setConfirm(false)
    submitButton.current?.focus()
  }

  return (
    <section
      ref={section}
      id="change-password"
      tabIndex={-1}
      className="account-card"
      aria-labelledby={`${id}-title`}
    >
      <h2 className="text-xl font-bold" id={`${id}-title`}>
        {t('auth.changePassword')}
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">{t('auth.changePasswordDescription')}</p>
      <form
        noValidate
        onSubmit={form.handleSubmit(() => {
          if (!wait) setConfirm(true)
        })}
        className="mt-5 grid max-w-xl gap-4"
      >
        {fields.map((field) => (
          <FormField
            key={field}
            id={`${id}-${field}`}
            label={t(`auth.field.${field}`)}
            required
            error={errors[field]?.message}
          >
            <PasswordInput
              {...form.register(field)}
              id={`${id}-${field}`}
              required
              autoComplete={field === 'current_password' ? 'current-password' : 'new-password'}
              aria-invalid={Boolean(errors[field]) || undefined}
              aria-describedby={errors[field] ? `${id}-${field}-error` : undefined}
            />
          </FormField>
        ))}
        <div className="grid justify-items-start gap-3">
          <LoadingButton
            ref={submitButton}
            type="submit"
            pending={isSubmitting}
            disabled={wait > 0}
          >
            {t('auth.changePassword')}
          </LoadingButton>
          <FormFailure error={error} wait={wait} />
        </div>
      </form>
      <ConfirmDialog
        open={confirm}
        onCancel={cancelConfirmation}
        title={t('auth.changePasswordQuestion')}
        description={t('auth.changePasswordDescription')}
        confirmLabel={t('auth.changePassword')}
        onConfirm={() => {
          setConfirm(false)
          void form.handleSubmit(save)()
        }}
      />
    </section>
  )
}
