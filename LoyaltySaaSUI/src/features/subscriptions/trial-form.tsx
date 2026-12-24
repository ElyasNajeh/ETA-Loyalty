import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import * as z from 'zod/mini'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { FormFailure } from '@/features/auth/form-controls'
import { useRetrySeconds } from '@/features/auth/use-retry-seconds'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import {
  merchantBillingApi,
  useBillingApi,
  type Extension,
  type Period,
  type Trial,
  type TrialPreview,
} from './api'
import { OperationSummary } from './operation-summary'

const schema = z.object({
  days: z
    .string()
    .check(
      z.refine(
        (value) => /^\d{1,3}$/.test(value) && Number(value) > 0 && Number(value) <= 365,
        'billing.validation.days',
      ),
    ),
})

export function TrialForm({
  merchant,
  branch,
  extending,
  days,
  close,
  onSaved,
}: {
  merchant: string
  branch: string
  extending: boolean
  days: number
  close: () => void
  onSaved: (result: Period) => void
}) {
  const { t } = useTranslation()
  const api = useBillingApi()
  const lock = useSubmissionLock()
  const form = useValidatedForm(schema, { days: String(days) })
  const duration = form.watch('days')
  const { errors, isDirty } = form.formState
  const [preview, setPreview] = useState<{
    key: string
    result: TrialPreview
    payload: Trial | Extension
  }>()
  const [confirmed, setConfirmed] = useState<Trial | Extension>()
  const [discard, setDiscard] = useState(false)
  const [phase, setPhase] = useState<'preview' | 'confirm'>()
  const [error, setError] = useState<ApiError>()
  const wait = useRetrySeconds(error?.info.retryAt)
  const path = `${merchantBillingApi(merchant)}/trial${extending ? '/extension' : ''}`
  const key = duration
  const quote = preview?.key === key ? preview : undefined
  const dirty = isDirty
  const title = t(extending ? 'billing.extendTrial' : 'billing.grantTrial')

  async function run(action: 'preview' | 'confirm', payload: Trial | Extension) {
    setConfirmed(undefined)
    await lock(async () => {
      setPhase(action)
      setError(undefined)
      try {
        if (action === 'preview') {
          setPreview(undefined)
          const result = await api.request<TrialPreview>(`${path}/preview`, {
            method: 'POST',
            data: payload,
          })
          setPreview({
            key,
            result,
            payload: extending
              ? { ...payload, expected_expires_at: result.current_expiration }
              : payload,
          })
        } else {
          const result = await api.request<Period>(path, { method: 'POST', data: payload })
          onSaved(result)
        }
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        if (issue.info.status === 409) setPreview(undefined)
        if (!mapFieldErrors(issue, ['days'], form.setError)) setError(issue)
      } finally {
        setPhase(undefined)
      }
    })
  }

  return (
    <section className="account-card grid gap-4">
      <h2 className="text-xl font-bold">{title}</h2>
      <UnsavedChanges dirty={dirty} pending={Boolean(phase)} />
      <form
        noValidate
        className="grid gap-4"
        onSubmit={form.handleSubmit(({ days: input }) => {
          if (!wait)
            void run(
              'preview',
              extending
                ? { days: Number(input), branch_id: branch }
                : { days: Number(input), branch_ids: [branch] },
            )
        })}
      >
        <fieldset disabled={Boolean(phase)} className="grid min-w-0 gap-3">
          <div className="max-w-sm">
            <TextField
              label={t(extending ? 'billing.additionalDays' : 'billing.trialDays')}
              field={form.register('days')}
              inputMode="decimal"
              dir="ltr"
              required
              error={errors.days?.message}
            />
          </div>
        </fieldset>
        {quote && <OperationSummary quote={quote.result} />}
        <FormFailure error={error} wait={wait} />
        <div className="flex flex-wrap gap-2">
          <LoadingButton
            type="submit"
            variant="outline"
            pending={phase === 'preview'}
            disabled={Boolean(phase) || wait > 0}
          >
            {t('billing.preview')}
          </LoadingButton>
          <LoadingButton
            pending={phase === 'confirm'}
            disabled={!quote || Boolean(phase) || wait > 0}
            onClick={() => {
              if (quote) setConfirmed(quote.payload)
            }}
          >
            {title}
          </LoadingButton>
          <Button
            variant="ghost"
            disabled={Boolean(phase)}
            onClick={() => (dirty ? setDiscard(true) : close())}
          >
            {t('actions.cancel')}
          </Button>
        </div>
      </form>
      <ConfirmDialog
        open={Boolean(confirmed)}
        title={title}
        description={t('billing.confirmTrial')}
        confirmLabel={title}
        onCancel={() => setConfirmed(undefined)}
        onConfirm={() => {
          if (confirmed) void run('confirm', confirmed)
        }}
      />
      <ConfirmDialog
        open={discard}
        title={t('auth.discardTitle')}
        description={t('auth.discardDescription')}
        confirmLabel={t('auth.discard')}
        onConfirm={close}
        onCancel={() => setDiscard(false)}
      />
    </section>
  )
}
