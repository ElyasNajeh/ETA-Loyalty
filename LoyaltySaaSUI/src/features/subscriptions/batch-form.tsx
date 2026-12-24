import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { useRetrySeconds } from '@/features/auth/use-retry-seconds'
import { translatedField } from '@/features/merchants/data-format'
import { usePreferences } from '@/features/preferences/context'
import type { components } from '@/lib/api/generated'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { merchantBillingApi, merchantBillingPath, useBillingApi } from './api'
import { BranchCoverage, type SelectedBranches } from './branch-coverage'
import { date, fromCents, money, usdCents } from './format'
import { methods } from './list-state'
import { ReceiptButton } from './receipt-button'

type BatchRequest = components['schemas']['BatchRequest']
type BatchPreview = components['schemas']['BatchPreview']
type ConfirmBatch = components['schemas']['ConfirmBatch']
type ConfirmedBatch = components['schemas']['ConfirmedBatch']
type Draft = { plan: 'ANNUAL' | 'SEMI_ANNUAL'; price: string }
const initialBranch: Draft = { plan: 'ANNUAL', price: '' }
const limit = 20

export function BatchForm({
  merchant,
  today,
  close,
}: {
  merchant: string
  today: string
  close: () => void
}) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useBillingApi()
  const client = useQueryClient()
  const lock = useSubmissionLock()
  const [selected, setSelected] = useState<SelectedBranches>({})
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [error, setError] = useState<ApiError>()
  const [selectionError, setSelectionError] = useState(false)
  const [preview, setPreview] = useState<{ key: string; result: BatchPreview }>()
  const [confirmation, setConfirmation] = useState<ConfirmBatch>()
  const [retry, setRetry] = useState<ConfirmBatch>()
  const [saved, setSaved] = useState<ConfirmedBatch>()
  const [pending, setPending] = useState<'preview' | 'confirm'>()
  const [discard, setDiscard] = useState(false)
  const wait = useRetrySeconds(error?.info.retryAt)
  const form = useValidatedForm(
    z.object({
      method: z.enum(methods),
      paid_at: z.iso
        .date({ error: 'billing.validation.paymentDate' })
        .check(z.refine((value) => value <= today, 'billing.validation.future')),
      notes: z.string().check(z.maxLength(1000, 'billing.validation.notes')),
    }),
    { method: 'CASH', paid_at: today, notes: '' },
  )
  const ids = Object.keys(selected).sort()
  const payload: BatchRequest = {
    branches: ids.map((id) => {
      const draft = drafts[id] ?? initialBranch
      const amount = usdCents(draft.price)
      return {
        branch_id: id,
        subscription_type: draft.plan,
        agreed_price: amount ? fromCents(amount) : null,
      }
    }),
  }
  const invalidPrice = ids.find((id) => drafts[id]?.price && !(usdCents(drafts[id].price) ?? 0n))
  const key = JSON.stringify(payload)
  const quote = preview?.key === key ? preview.result : undefined
  const path = `${merchantBillingApi(merchant)}/purchase/batch`
  const dirty = ids.length > 0 || form.formState.isDirty

  async function getPreview() {
    setSelectionError(ids.length < 2 || ids.length > limit)
    if (ids.length < 2 || ids.length > limit || invalidPrice || wait) return
    await lock(async () => {
      setPending('preview')
      setError(undefined)
      setPreview(undefined)
      try {
        setPreview({
          key,
          result: await api.request<BatchPreview>(`${path}/preview`, {
            method: 'POST',
            data: payload,
          }),
        })
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind !== 'cancelled') setError(issue)
      } finally {
        setPending(undefined)
      }
    })
  }

  async function confirm(data: ConfirmBatch) {
    setConfirmation(undefined)
    await lock(async () => {
      setPending('confirm')
      setError(undefined)
      try {
        const result = await api.request<ConfirmedBatch>(path, { method: 'POST', data })
        setRetry(undefined)
        setSaved(result)
        toast.success(t('billing.paymentSaved'))
        for (const queryKey of [
          api.merchant(merchant),
          api.statusLists,
          api.summary,
          api.periods,
          api.payments,
        ])
          void client.invalidateQueries({ queryKey })
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        if (issue.kind !== 'http' || (issue.info.status ?? 0) >= 500) setRetry(data)
        else if (issue.info.status !== 429) {
          setRetry(undefined)
          if (issue.info.status === 409) setPreview(undefined)
        }
        setError(issue)
      } finally {
        setPending(undefined)
      }
    })
  }

  if (saved)
    return (
      <section className="account-card grid gap-3">
        <h2 className="font-bold">{t('billing.paymentSaved')}</h2>
        <bdi>{money(saved.total, language)}</bdi>
        <div className="flex flex-wrap gap-2">
          <ReceiptButton payment={saved.id} batch />
          <Button variant="outline" asChild>
            <Link to={`${merchantBillingPath(merchant)}/payments?batch_id=${saved.id}`}>
              {t('billing.relatedPayments')}
            </Link>
          </Button>
          <Button variant="ghost" onClick={close}>
            {t('actions.close')}
          </Button>
        </div>
      </section>
    )

  return (
    <section className="account-card grid gap-3">
      <h2 className="text-lg font-bold">{t('billing.batchCheckout')}</h2>
      <p className="text-sm text-muted-foreground">{t('billing.batchHelp')}</p>
      <UnsavedChanges dirty={dirty || Boolean(retry)} pending={Boolean(pending)} />
      <form
        className="grid gap-3"
        noValidate
        onSubmit={form.handleSubmit((draft) => {
          if (!quote?.total || pending || retry || wait) return
          const prices = new Map(quote.branches.map((item) => [item.branch.id, item.quote]))
          const branches = payload.branches.flatMap((entry) => {
            const price = prices.get(entry.branch_id)
            return price?.final_price
              ? [
                  {
                    ...entry,
                    amount: price.final_price,
                    quote: price.quote,
                    quoted_at: price.quoted_at,
                  },
                ]
              : []
          })
          if (branches.length !== payload.branches.length) return
          setConfirmation({
            branches,
            idempotency_key: crypto.randomUUID(),
            method: draft.method,
            paid_at: draft.paid_at,
            notes: draft.notes.trim() || null,
            total: quote.total,
          })
        })}
      >
        <fieldset disabled={Boolean(pending || retry)} className="grid min-w-0 gap-3">
          <BranchCoverage
            merchant={merchant}
            selected={selected}
            onSelect={(next) => {
              if (Object.keys(next).length <= limit) {
                setSelected(next)
                setSelectionError(false)
              } else setSelectionError(true)
            }}
          />
          {selectionError && (
            <p role="alert" className="text-sm text-danger">
              {t('billing.batchLimit')}
            </p>
          )}
          {ids.map((id) => {
            const branch = drafts[id] ?? initialBranch
            return (
              <div
                key={id}
                className="grid items-end gap-2 border-b border-border pb-2 sm:grid-cols-3"
              >
                <bdi className="min-w-0 wrap-anywhere font-semibold">{selected[id]}</bdi>
                <label className="grid gap-1 text-sm font-semibold">
                  {t('billing.planLabel')}
                  <select
                    className="auth-input"
                    value={branch.plan}
                    onChange={(event) => {
                      const plan =
                        event.currentTarget.value === 'SEMI_ANNUAL' ? 'SEMI_ANNUAL' : 'ANNUAL'
                      setDrafts({ ...drafts, [id]: { ...branch, plan } })
                    }}
                  >
                    <option value="ANNUAL">{t('billing.plan.ANNUAL')}</option>
                    <option value="SEMI_ANNUAL">{t('billing.plan.SEMI_ANNUAL')}</option>
                  </select>
                </label>
                <label className="grid gap-1 text-sm font-semibold">
                  {t('billing.agreedPrice')}
                  <input
                    className="auth-input"
                    dir="ltr"
                    inputMode="decimal"
                    value={branch.price}
                    aria-invalid={invalidPrice === id || undefined}
                    onChange={(event) =>
                      setDrafts({
                        ...drafts,
                        [id]: { ...branch, price: event.currentTarget.value },
                      })
                    }
                  />
                </label>
              </div>
            )
          })}
          {invalidPrice && (
            <p role="alert" className="text-sm text-danger">
              {t('billing.validation.amount')}
            </p>
          )}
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
            <TextField
              type="date"
              label={t('billing.paidOn')}
              field={form.register('paid_at')}
              error={form.formState.errors.paid_at?.message}
              required
              dir="ltr"
            />
            <TextField
              label={t('billing.notes')}
              field={form.register('notes')}
              error={form.formState.errors.notes?.message}
              multiline
            />
          </div>
        </fieldset>
        {quote && (
          <div className="grid gap-2 rounded-lg border border-border p-2">
            <ul className="grid divide-y divide-border">
              {quote.branches.map(({ branch, status, current_expiration, quote: price, issue }) => (
                <li
                  key={branch.id}
                  className="grid gap-2 py-2 text-sm md:grid-cols-3 xl:grid-cols-5"
                >
                  <div>
                    <strong>
                      {translatedField(branch.name, branch.name_ar, branch.name_en, language) ??
                        branch.name}
                    </strong>
                    <p>{t(branch.is_active ? 'billing.enabled' : 'billing.disabled')}</p>
                  </div>
                  <div>
                    {t(`billing.branchStatus.${status}`)}
                    <p>{date(current_expiration, language)}</p>
                  </div>
                  {price ? (
                    <>
                      <div>
                        {t(`billing.operationTypes.${price.payment_type}`)}
                        <p>{t(`billing.plan.${price.subscription_type}`)}</p>
                      </div>
                      <bdi>
                        {date(price.starts_at, language)} – {date(price.expires_at, language)}
                      </bdi>
                      <div>
                        {price.final_price === null ? (
                          t('billing.customRequired')
                        ) : (
                          <bdi className="font-bold">{money(price.final_price, language)}</bdi>
                        )}
                        {price.original_price !== null && (
                          <p>
                            {t('billing.originalPrice')}{' '}
                            <bdi>{money(price.original_price, language)}</bdi>
                          </p>
                        )}
                        {usdCents(price.discount) ? (
                          <p>
                            {t('billing.discount')} <bdi>{money(price.discount, language)}</bdi>
                          </p>
                        ) : null}
                      </div>
                    </>
                  ) : (
                    <p className="text-danger md:col-span-3">
                      {t(issue ? `billing.errors.${issue}` : 'api.server')}
                    </p>
                  )}
                </li>
              ))}
            </ul>
            <p className="font-bold">
              {t('billing.finalPrice')} <bdi>{money(quote.total, language)}</bdi>
            </p>
          </div>
        )}
        <FormFailure error={error} wait={wait} />
        {retry && <p role="status">{t('billing.paymentUncertain')}</p>}
        <div className="flex flex-wrap gap-2">
          {retry ? (
            <LoadingButton
              pending={pending === 'confirm'}
              disabled={wait > 0}
              onClick={() => void confirm(retry)}
            >
              {t('billing.retryPayment')}
            </LoadingButton>
          ) : (
            <>
              <LoadingButton
                variant="outline"
                pending={pending === 'preview'}
                disabled={Boolean(pending) || wait > 0}
                onClick={() => void getPreview()}
              >
                {t('billing.preview')}
              </LoadingButton>
              <LoadingButton
                type="submit"
                pending={pending === 'confirm'}
                disabled={!quote?.total || Boolean(pending) || wait > 0}
              >
                {t('billing.reviewPayment')}
              </LoadingButton>
            </>
          )}
          <Button
            variant="ghost"
            disabled={Boolean(pending)}
            onClick={() => (dirty || retry ? setDiscard(true) : close())}
          >
            {t('actions.cancel')}
          </Button>
        </div>
      </form>
      <ConfirmDialog
        open={Boolean(confirmation)}
        title={t('billing.confirmPayment')}
        description={t('billing.confirmBatch')}
        confirmLabel={t('billing.recordPayment')}
        onCancel={() => setConfirmation(undefined)}
        onConfirm={() => {
          if (confirmation) void confirm(confirmation)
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
