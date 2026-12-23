import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { toast } from 'sonner'
import { AsyncContent } from '@/components/shared/async-content'
import { LoadingButton } from '@/components/shared/loading-button'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { useRetrySeconds } from '@/features/auth/use-retry-seconds'
import { usePreferences } from '@/features/preferences/context'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { formatDate } from '@/lib/format'
import { merchantApi, useMerchantsApi, validId, type Owner, type PasswordReplacement } from './api'
import { Details } from './detail-page'
import { NewPasswordField, OwnerInputs } from './form-fields'
import { ownerPasswordSchema, ownerSchema, type OwnerFields } from './forms'
import { StatusAction, StatusBadge } from './presentation'

export function Component() {
  const { t } = useTranslation()
  const { merchantId = '' } = useParams()
  const api = useMerchantsApi()
  const owner = useQuery<Owner, ApiError>({
    queryKey: api.owner(merchantId),
    enabled: validId(merchantId),
    retry: false,
    queryFn: ({ signal }) => api.request(`${merchantApi(merchantId)}/owner`, { signal }),
  })
  return (
    <section className="account-card grid gap-4">
      <h2 className="text-xl font-bold">{t('manage.owner')}</h2>
      {owner.data ? (
        <OwnerAccount key={owner.data.id} owner={owner.data} merchantId={merchantId} />
      ) : owner.isPending ? (
        <AsyncContent state="loading" />
      ) : owner.error?.info.status === 404 ? (
        <AsyncContent
          state="empty"
          title={t('manage.noOwner')}
          description={t('manage.noOwnerDescription')}
        />
      ) : (
        <AsyncContent
          state="error"
          title={t('feedback.errorTitle')}
          description={t('feedback.errorDescription')}
          error={owner.error ?? undefined}
          retry={() => void owner.refetch()}
        />
      )}
    </section>
  )
}

function OwnerAccount({ owner, merchantId }: { owner: Owner; merchantId: string }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const [mode, setMode] = useState<'details' | 'edit' | 'password'>('details')
  const api = useMerchantsApi()
  const cache = useQueryClient()
  const path = `/merchant-owners/${owner.id}`
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge active={owner.is_active} />
        {mode === 'details' && (
          <StatusAction
            scope="owner"
            active={owner.is_active}
            onChange={async (is_active) => {
              const updated = await api.request<Owner>(`${path}/status`, {
                method: 'PUT',
                data: { is_active },
              })
              cache.setQueryData(api.owner(merchantId), updated)
            }}
          />
        )}
      </div>
      {mode === 'details' && (
        <>
          <Details
            rows={[
              [t('auth.fullName'), owner.full_name],
              [t('auth.username'), owner.username],
              [t('auth.email'), owner.email],
              [t('manage.sort.created_at'), formatDate(owner.created_at, language)],
            ]}
          />
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setMode('edit')}>
              {t('manage.editOwner')}
            </Button>
            <Button variant="outline" onClick={() => setMode('password')}>
              {t('manage.resetOwnerPassword')}
            </Button>
          </div>
        </>
      )}
      {mode === 'edit' && (
        <OwnerEditor
          owner={owner}
          onCancel={() => setMode('details')}
          onSave={async (data) => {
            const updated = await api.request<Owner>(path, { method: 'PATCH', data })
            cache.setQueryData(api.owner(merchantId), updated)
            setMode('details')
          }}
        />
      )}
      {mode === 'password' && (
        <OwnerReset
          onCancel={() => setMode('details')}
          onSave={async (data) => {
            await api.request(`${path}/password`, { method: 'PUT', data })
            setMode('details')
          }}
        />
      )}
    </>
  )
}

function CancelEdit({
  dirty,
  pending,
  close,
}: {
  dirty: boolean
  pending: boolean
  close: () => void
}) {
  const { t } = useTranslation()
  const trigger = (
    <Button variant="outline" disabled={pending}>
      {t('actions.cancel')}
    </Button>
  )
  return dirty ? (
    <ConfirmDialog
      trigger={trigger}
      title={t('auth.discardTitle')}
      description={t('auth.discardDescription')}
      confirmLabel={t('auth.discard')}
      onConfirm={close}
    />
  ) : (
    <Button variant="outline" onClick={close} disabled={pending}>
      {t('actions.cancel')}
    </Button>
  )
}

function OwnerEditor({
  owner,
  onCancel,
  onSave,
}: {
  owner: Owner
  onCancel: () => void
  onSave: (data: OwnerFields) => Promise<void>
}) {
  const { t } = useTranslation()
  const form = useValidatedForm(ownerSchema, {
    full_name: owner.full_name,
    username: owner.username,
    email: owner.email,
  })
  const { isDirty, isSubmitting, errors } = form.formState
  const [error, setError] = useState<ApiError>()
  const wait = useRetrySeconds(error?.info.retryAt)
  const lock = useSubmissionLock()
  return (
    <form
      noValidate
      className="grid gap-4"
      onSubmit={form.handleSubmit((values) =>
        lock(async () => {
          if (!isDirty || wait) return
          setError(undefined)
          try {
            await onSave(values)
            toast.success(t('manage.ownerSaved'))
          } catch (failure) {
            const issue = normalizeApiError(failure)
            if (issue.kind === 'cancelled') return
            if (issue.info.code === 'USERNAME_IN_USE' || issue.info.code === 'EMAIL_IN_USE') {
              form.setError(
                issue.info.code === 'USERNAME_IN_USE' ? 'username' : 'email',
                { message: issue.messageKey },
                { shouldFocus: true },
              )
            } else if (!mapFieldErrors(issue, ['full_name', 'username', 'email'], form.setError))
              setError(issue)
          }
        }),
      )}
    >
      <UnsavedChanges dirty={isDirty} pending={isSubmitting} />
      <OwnerInputs bind={(key) => ({ field: form.register(key), error: errors[key]?.message })} />
      <FormFailure error={error} wait={wait} />
      <div className="flex flex-wrap gap-2">
        <LoadingButton type="submit" pending={isSubmitting} disabled={!isDirty || wait > 0}>
          {t('actions.save')}
        </LoadingButton>
        <CancelEdit dirty={isDirty} pending={isSubmitting} close={onCancel} />
      </div>
    </form>
  )
}

function OwnerReset({
  onCancel,
  onSave,
}: {
  onCancel: () => void
  onSave: (data: PasswordReplacement) => Promise<void>
}) {
  const { t } = useTranslation()
  const form = useValidatedForm(ownerPasswordSchema, {
    new_password: '',
    password_confirmation: '',
  })
  const { isDirty, isSubmitting, errors } = form.formState
  const [confirm, setConfirm] = useState(false)
  const [error, setError] = useState<ApiError>()
  const wait = useRetrySeconds(error?.info.retryAt)
  const lock = useSubmissionLock()
  return (
    <form
      noValidate
      className="grid gap-4"
      onSubmit={form.handleSubmit(() => {
        if (!wait) setConfirm(true)
      })}
    >
      <UnsavedChanges dirty={isDirty} pending={isSubmitting} />
      <p className="text-sm text-muted-foreground">{t('manage.ownerResetDescription')}</p>
      <p className="text-sm text-muted-foreground">{t('auth.passwordLength')}</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <NewPasswordField
          label={t('auth.field.new_password')}
          field={form.register('new_password')}
          error={errors.new_password?.message}
        />
        <NewPasswordField
          label={t('auth.field.password_confirmation')}
          field={form.register('password_confirmation')}
          error={errors.password_confirmation?.message}
        />
      </div>
      <FormFailure error={error} wait={wait} />
      <div className="flex flex-wrap gap-2">
        <LoadingButton type="submit" pending={isSubmitting} disabled={wait > 0}>
          {t('manage.resetOwnerPassword')}
        </LoadingButton>
        <CancelEdit dirty={isDirty} pending={isSubmitting} close={onCancel} />
      </div>
      <ConfirmDialog
        open={confirm}
        onCancel={() => setConfirm(false)}
        title={t('manage.resetOwnerPassword')}
        description={t('manage.ownerResetDescription')}
        confirmLabel={t('manage.resetOwnerPassword')}
        onConfirm={() => {
          setConfirm(false)
          void form.handleSubmit((values) =>
            lock(async () => {
              setError(undefined)
              try {
                await onSave(values)
                form.reset()
                toast.success(t('manage.ownerPasswordReset'))
              } catch (failure) {
                const issue = normalizeApiError(failure)
                if (
                  issue.kind !== 'cancelled' &&
                  !mapFieldErrors(issue, ['new_password', 'password_confirmation'], form.setError)
                )
                  setError(issue)
              }
            }),
          )()
        }}
      />
    </form>
  )
}
