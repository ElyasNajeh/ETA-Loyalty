import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import * as z from 'zod/mini'
import { FormField } from '@/components/shared/form-field'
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
  type CheckoutQuote,
  type Confirmation,
  type Confirmed,
  type Purchase,
} from './api'
import { fromCents, usdCents } from './format'
import { OperationSummary } from './operation-summary'
import { methods } from './list-state'

function schemaFor(today: string) {
  return z
    .object({
      plan: z.enum(['ANNUAL', 'SEMI_ANNUAL']),
      custom: z.boolean(),
      agreed_price: z.string(),
      paid_at: z.iso
        .date({ error: 'billing.validation.paymentDate' })
        .check(z.refine((value) => value <= today, 'billing.validation.future')),
      method: z.enum(methods),
      notes: z.string().check(z.maxLength(1000, 'billing.validation.notes')),
    })
    .check(
      z.refine((value) => !value.custom || (usdCents(value.agreed_price) ?? 0n) > 0n, {
        path: ['agreed_price'],
        error: 'billing.validation.amount',
      }),
    )
}

type ConfirmData = Purchase & { payment: Confirmation }

export function PaidForm({
  merchant,
  today,
  branch,
  paymentType,
  close,
  onSaved,
}: {
  merchant: string
  today: string
  branch: string
  paymentType: Purchase['payment_type']
  close: () => void
  onSaved: (result: Confirmed) => void
}) {
  const { t } = useTranslation()
  const api = useBillingApi()
  const lock = useSubmissionLock()
  const path = `${merchantBillingApi(merchant)}/purchase`
  const form = useValidatedForm(schemaFor(today), {
    plan: 'ANNUAL',
    custom: false,
    agreed_price: '',
    paid_at: today,
    method: 'CASH',
    notes: '',
  })
  const values = form.watch()
  const [preview, setPreview] = useState<{ request: string; quote: CheckoutQuote }>()
  const [confirm, setConfirm] = useState<ConfirmData>()
  const [retry, setRetry] = useState<ConfirmData>()
  const [pending, setPending] = useState<'preview' | 'save'>()
  const [discard, setDiscard] = useState(false)
  const [error, setError] = useState<ApiError>()
  const wait = useRetrySeconds(error?.info.retryAt)
  const { errors, isDirty } = form.formState
  const dirty = isDirty || Boolean(retry)
  const price = values.custom ? usdCents(values.agreed_price) : undefined
  const agreed_price = price === undefined ? null : fromCents(price)
  const request: Purchase = {
    branch_ids: [branch],
    subscription_type: values.plan === 'SEMI_ANNUAL' ? 'SEMI_ANNUAL' : 'ANNUAL',
    payment_type: paymentType,
    agreed_price,
  }
  const requestKey = JSON.stringify(request)
  const quote = preview?.request === requestKey ? preview.quote : undefined

  async function getQuote() {
    if (wait > 0 || retry) return
    if (!(await form.trigger(['agreed_price'], { shouldFocus: true }))) return
    await lock(async () => {
      setPending('preview')
      setError(undefined)
      setPreview(undefined)
      try {
        const value = await api.request<CheckoutQuote>(`${path}/preview`, {
          method: 'POST',
          data: request,
        })
        setPreview({ request: requestKey, quote: value })
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind !== 'cancelled' && !mapFieldErrors(issue, ['agreed_price'], form.setError))
          setError(issue)
      } finally {
        setPending(undefined)
      }
    })
  }
  async function execute(data: ConfirmData) {
    setConfirm(undefined)
    await lock(async () => {
      setPending('save')
      setError(undefined)
      try {
        const outcome = await api.request<Confirmed>(path, { method: 'POST', data })
        setRetry(undefined)
        onSaved(outcome)
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        if (issue.kind !== 'http' || (issue.info.status ?? 0) >= 500) setRetry(data)
        else if (issue.info.status !== 429) {
          setRetry(undefined)
          if (issue.info.code === 'STALE_PRICE_QUOTE' || issue.info.status === 409)
            setPreview(undefined)
        }
        const field = issue.info.code === 'PAYMENT_DATE_IN_FUTURE' ? 'paid_at' : undefined
        if (field)
          form.setError(field, { message: 'billing.validation.future' }, { shouldFocus: true })
        else if (
          !mapFieldErrors(issue, ['paid_at', 'notes', 'method', 'agreed_price'], form.setError)
        )
          setError(issue)
      } finally {
        setPending(undefined)
      }
    })
  }

  return (
    <section className="account-card grid gap-4">
      <h2 className="text-xl font-bold" tabIndex={-1}>
        {t(paymentType === 'RENEWAL' ? 'billing.renew' : 'billing.activate')}
      </h2>
      <UnsavedChanges dirty={dirty} pending={Boolean(pending)} />
      <form
        noValidate
        className="grid gap-4"
        onSubmit={form.handleSubmit((draft) => {
          if (!quote || quote.final_price == null || pending || retry || wait) return
          setConfirm({
            ...request,
            payment: {
              idempotency_key: crypto.randomUUID(),
              quote: quote.quote,
              quoted_at: quote.quoted_at,
              method: draft.method,
              paid_at: draft.paid_at,
              amount: quote.final_price,
              notes: draft.notes.trim() || null,
            },
          })
        })}
      >
        <fieldset disabled={Boolean(pending) || Boolean(retry)} className="grid min-w-0 gap-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="grid gap-1 text-sm font-semibold">
              {t('billing.planLabel')}
              <select className="auth-input" {...form.register('plan')}>
                {(['ANNUAL', 'SEMI_ANNUAL'] as const).map((plan) => (
                  <option value={plan} key={plan}>
                    {t(`billing.plan.${plan}`)}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex min-h-11 items-center gap-2 text-sm font-semibold">
              <input
                type="checkbox"
                className="size-4 accent-primary"
                {...form.register('custom')}
              />
              {t('billing.customPrice')}
            </label>
            {values.custom && (
              <TextField
                label={t('billing.agreedPrice')}
                field={form.register('agreed_price')}
                dir="ltr"
                required
                inputMode="decimal"
                error={errors.agreed_price?.message}
              />
            )}
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="grid gap-1 text-sm font-semibold">
              {t('billing.method')}
              <select className="auth-input" {...form.register('method')}>
                {methods.map((method) => (
                  <option key={method} value={method}>
                    {t(`billing.methods.${method}`)}
                  </option>
                ))}
              </select>
            </label>
            <FormField
              id={`payment-date-${merchant}`}
              label={t('billing.paidOn')}
              error={errors.paid_at?.message}
              required
            >
              <input
                className="auth-input"
                type="date"
                max={today}
                dir="ltr"
                required
                id={`payment-date-${merchant}`}
                aria-describedby={errors.paid_at ? `payment-date-${merchant}-error` : undefined}
                aria-invalid={Boolean(errors.paid_at) || undefined}
                {...form.register('paid_at')}
              />
            </FormField>
            <div className="sm:col-span-2">
              <TextField
                label={t('billing.notes')}
                field={form.register('notes')}
                multiline
                error={errors.notes?.message}
              />
            </div>
          </div>
        </fieldset>
        {quote && <OperationSummary quote={quote} />}
        <FormFailure error={error} wait={wait} />
        {retry && (
          <p role="status" className="text-sm">
            {t('billing.paymentUncertain')}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          {retry ? (
            <LoadingButton
              pending={pending === 'save'}
              disabled={wait > 0}
              onClick={() => void execute(retry)}
            >
              {t('billing.retryPayment')}
            </LoadingButton>
          ) : (
            <>
              <LoadingButton
                variant="outline"
                pending={pending === 'preview'}
                disabled={Boolean(pending) || wait > 0}
                onClick={() => void getQuote()}
              >
                {t('billing.preview')}
              </LoadingButton>
              <LoadingButton
                type="submit"
                pending={pending === 'save'}
                disabled={quote?.final_price == null || Boolean(pending) || wait > 0}
              >
                {t('billing.reviewPayment')}
              </LoadingButton>
            </>
          )}
          <Button
            variant="ghost"
            disabled={Boolean(pending)}
            onClick={() => (dirty ? setDiscard(true) : close())}
          >
            {t('actions.cancel')}
          </Button>
        </div>
      </form>
      <ConfirmDialog
        open={Boolean(confirm)}
        title={t('billing.confirmPayment')}
        description={t('billing.confirmPaymentHelp')}
        confirmLabel={t('billing.recordPayment')}
        onCancel={() => setConfirm(undefined)}
        onConfirm={() => {
          if (confirm) void execute(confirm)
        }}
      />
      <ConfirmDialog
        open={discard}
        title={t('auth.discardTitle')}
        description={t(retry ? 'billing.paymentUncertain' : 'auth.discardDescription')}
        confirmLabel={t('auth.discard')}
        onCancel={() => setDiscard(false)}
        onConfirm={close}
      />
    </section>
  )
}
