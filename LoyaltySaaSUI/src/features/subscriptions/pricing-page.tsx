import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { AsyncContent } from '@/components/shared/async-content'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { FormFailure } from '@/features/auth/form-controls'
import { PageHeader } from '@/features/merchants/presentation'
import { usePreferences } from '@/features/preferences/context'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { formatInteger } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { base, billingPath, useBillingApi, type Pricing } from './api'
import { fromCents, money, usdCents } from './format'

const keys = [
  'annual_base_price',
  'annual_extra_branch_price',
  'semiannual_base_price',
  'semiannual_extra_branch_price',
  'default_trial_days',
  'auto_pricing_max_branches',
] as const
const amount = z
  .string()
  .check(z.refine((value) => (usdCents(value) ?? 0n) > 0n, 'billing.validation.amount'))
const whole = (max: number) =>
  z
    .string()
    .check(
      z.refine(
        (value) => /^\d{1,10}$/.test(value) && Number(value) > 0 && Number(value) <= max,
        max === 365 ? 'billing.validation.days' : 'billing.validation.limit',
      ),
    )
const schema = z
  .object({
    annual_base_price: amount,
    annual_extra_branch_price: amount,
    semiannual_base_price: amount,
    semiannual_extra_branch_price: amount,
    default_trial_days: whole(365),
    auto_pricing_max_branches: whole(2_147_483_647),
  })
  .check(
    z.refine(
      (value) => {
        const extra = Number(value.auto_pricing_max_branches) - 1
        if (!Number.isSafeInteger(extra) || extra < 0) return true
        return (['annual', 'semiannual'] as const).every(
          (plan) =>
            (usdCents(value[`${plan}_base_price`]) ?? 0n) +
              BigInt(extra) * (usdCents(value[`${plan}_extra_branch_price`]) ?? 0n) <=
            999999999999n,
        )
      },
      { path: ['auto_pricing_max_branches'], error: 'billing.validation.priceLimit' },
    ),
  )

const defaults = (pricing: Pricing) => ({
  annual_base_price: pricing.annual_base_price,
  annual_extra_branch_price: pricing.annual_extra_branch_price,
  semiannual_base_price: pricing.semiannual_base_price,
  semiannual_extra_branch_price: pricing.semiannual_extra_branch_price,
  auto_pricing_max_branches: String(pricing.auto_pricing_max_branches),
  default_trial_days: String(pricing.default_trial_days),
})

export function Component() {
  const { t } = useTranslation()
  const api = useBillingApi()
  const query = useQuery<Pricing, ApiError>({
    queryKey: api.prices,
    queryFn: ({ signal }) => api.request(`${base}/settings`, { signal }),
  })
  return (
    <>
      <PageHeader
        title={t('billing.priceTitle')}
        back={{ to: billingPath, label: t('workspace.subscriptions') }}
      />
      {query.data ? (
        <PricingForm initial={query.data} />
      ) : query.error ? (
        <AsyncContent
          state="error"
          error={query.error}
          title={t('feedback.errorTitle')}
          description={t('feedback.errorDescription')}
          retry={() => void query.refetch()}
        />
      ) : (
        <AsyncContent state="loading" />
      )}
    </>
  )
}

function PricingForm({ initial }: { initial: Pricing }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useBillingApi()
  const cache = useQueryClient()
  const lock = useSubmissionLock()
  const [baseline, setBaseline] = useState(initial)
  const form = useValidatedForm(schema, defaults(baseline))
  const values = form.watch()
  const [previewPage, setPreviewPage] = useState(0)
  const [confirm, setConfirm] = useState<z.infer<typeof schema>>()
  const [error, setError] = useState<ApiError>()
  const [busy, setBusy] = useState(false)
  const { errors, isDirty } = form.formState
  const limit = /^\d{1,10}$/.test(values.auto_pricing_max_branches)
    ? Math.min(Number(values.auto_pricing_max_branches), 2_147_483_647)
    : 0
  const page = Math.min(previewPage, Math.max(0, Math.ceil(limit / 10) - 1))
  const counts = Array.from(
    { length: Math.max(0, Math.min(limit - page * 10, 10)) },
    (_, index) => page * 10 + index + 1,
  )
  function price(plan: 'annual' | 'semiannual', count: number) {
    const first = usdCents(values[`${plan}_base_price`])
    const extra = usdCents(values[`${plan}_extra_branch_price`])
    return first === undefined || extra === undefined || first === 0n || extra === 0n
      ? '—'
      : money(fromCents(first + extra * BigInt(count - 1)), language)
  }
  async function save(draft: z.infer<typeof schema>) {
    setConfirm(undefined)
    await lock(async () => {
      setError(undefined)
      setBusy(true)
      try {
        const updated = await api.request<Pricing>(`${base}/settings`, {
          method: 'PATCH',
          data: {
            ...draft,
            expected_updated_at: baseline.updated_at,
            default_trial_days: Number(draft.default_trial_days),
            auto_pricing_max_branches: Number(draft.auto_pricing_max_branches),
          },
        })
        cache.setQueryData(api.prices, updated)
        setBaseline(updated)
        form.reset(defaults(updated))
        toast.success(t('billing.settingsSaved'))
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind !== 'cancelled' && !mapFieldErrors(issue, keys, form.setError))
          setError(issue)
      } finally {
        setBusy(false)
      }
    })
  }
  async function reload() {
    await lock(async () => {
      setBusy(true)
      try {
        const current = await api.request<Pricing>(`${base}/settings`)
        cache.setQueryData(api.prices, current)
        setBaseline(current)
        form.reset(defaults(current))
        setError(undefined)
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind !== 'cancelled') setError(issue)
      } finally {
        setBusy(false)
      }
    })
  }
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <UnsavedChanges dirty={isDirty} pending={busy} />
      <form
        className="account-card grid content-start gap-4"
        noValidate
        onSubmit={form.handleSubmit((draft) => setConfirm(draft))}
      >
        <h2 className="text-xl font-bold">{t('billing.priceTitle')}</h2>
        <p className="text-sm text-muted-foreground">{t('billing.priceHelp')}</p>
        <fieldset disabled={busy} className="grid min-w-0 gap-3 sm:grid-cols-2">
          {keys.map((key) => (
            <TextField
              key={key}
              label={t(`billing.settings.${key}`)}
              field={form.register(key)}
              dir="ltr"
              required
              inputMode="decimal"
              error={errors[key]?.message}
            />
          ))}
        </fieldset>
        <FormFailure error={error} />
        <div className="flex flex-wrap gap-2">
          <LoadingButton type="submit" pending={busy} disabled={!isDirty}>
            {t('actions.save')}
          </LoadingButton>
          {error?.info.code === 'STALE_SUBSCRIPTION_SETTINGS' && (
            <Button variant="outline" disabled={busy} onClick={() => void reload()}>
              {t('billing.discardAndReload')}
            </Button>
          )}
        </div>
      </form>
      <section className="account-card grid content-start gap-3">
        <h2 className="text-xl font-bold">{t('billing.pricePreview')}</h2>
        <table className="w-full text-start text-sm">
          <thead className="border-b border-border">
            <tr>
              <th className="p-2 text-start" scope="col">
                {t('billing.branches')}
              </th>
              <th className="p-2 text-start" scope="col">
                {t('billing.plan.ANNUAL')}
              </th>
              <th className="p-2 text-start" scope="col">
                {t('billing.plan.SEMI_ANNUAL')}
              </th>
            </tr>
          </thead>
          <tbody>
            {counts.map((count) => (
              <tr key={count} className="border-b border-border">
                <th className="p-2 text-start" scope="row">
                  {formatInteger(count, language)}
                </th>
                <td className="p-2">
                  <bdi>{price('annual', count)}</bdi>
                </td>
                <td className="p-2">
                  <bdi>{price('semiannual', count)}</bdi>
                </td>
              </tr>
            ))}
            {limit > 0 && (
              <tr>
                <th className="p-2 text-start" scope="row">
                  {t('billing.aboveLimit', { value: formatInteger(limit, language) })}
                </th>
                <td className="p-2" colSpan={2}>
                  {t('billing.customPrice')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {limit > 10 && (
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              disabled={page === 0}
              onClick={() => setPreviewPage(page - 1)}
            >
              {t('billing.previous')}
            </Button>
            <Button
              variant="outline"
              disabled={(page + 1) * 10 >= limit}
              onClick={() => setPreviewPage(page + 1)}
            >
              {t('billing.next')}
            </Button>
          </div>
        )}
      </section>
      <ConfirmDialog
        open={Boolean(confirm)}
        title={t('billing.confirmSettings')}
        description={t('billing.priceHelp')}
        confirmLabel={t('actions.save')}
        onCancel={() => setConfirm(undefined)}
        onConfirm={() => {
          if (confirm) void save(confirm)
        }}
      />
    </div>
  )
}
