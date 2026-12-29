import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { LoadingButton } from '@/components/shared/loading-button'
import { Button } from '@/components/ui/button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { FormFailure } from '@/features/auth/form-controls'
import {
  hasCoverage,
  useOwnerApi,
  useOwnerBranch,
  useOwnerEntitlement,
  type Schema,
} from '@/features/merchant-workspace/api'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { formatDate, formatInteger } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { deliveryProviders, useMarketingPolicy } from './api'
import { DeliverySelect } from './delivery'

const path = '/my/marketing/birthday'
const message = z
  .string()
  .check(
    z.trim(),
    z.minLength(1, 'validation.required'),
    z.maxLength(500, 'marketingOwner.birthdayMessageLength'),
  )
const schema = z.object({
  enabled: z.boolean(),
  delivery_provider: z.enum(deliveryProviders),
  days_before: z
    .string()
    .check(
      z.refine(
        (value) => /^\d{1,3}$/.test(value) && Number(value) <= 366,
        'marketingOwner.birthdayDaysInvalid',
      ),
    ),
  local_time: z
    .string()
    .check(
      z.refine(
        (value) => /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value),
        'marketingOwner.birthdayTimeInvalid',
      ),
    ),
  message_ar: message,
  message_en: message,
  title_ar: z.string().check(z.trim(), z.maxLength(80, 'marketingOwner.titleLength')),
  title_en: z.string().check(z.trim(), z.maxLength(80, 'marketingOwner.titleLength')),
})
type Settings = Schema['BirthdaySettings']
type Schedule = Schema['BirthdayScheduleView']
const draft = (data: Settings | null) => ({
  enabled: data?.enabled ?? false,
  delivery_provider: data?.delivery_provider ?? 'GOOGLE',
  days_before: String(data?.days_before ?? 0),
  local_time: data?.local_time.slice(0, 5) ?? '09:00',
  message_ar: data?.message_ar ?? '',
  message_en: data?.message_en ?? '',
  title_ar: data?.title_ar ?? '',
  title_en: data?.title_en ?? '',
})

function useBirthdaySchedule() {
  const api = useOwnerApi()
  return useQuery<Schedule | null, ApiError>({
    queryKey: [...api.key, 'marketing', 'birthday'],
    queryFn: ({ signal }) => api.request(path, { signal }),
  })
}

export function BirthdayRecurring() {
  const { t } = useTranslation()
  const schedule = useBirthdaySchedule()
  const branch = useOwnerBranch()
  const { language } = useOwnerApi()
  return (
    <div className="grid gap-2 rounded-lg border border-border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">{t('marketingOwner.birthdayTitle')}</h2>
        <Button variant="outline" asChild>
          <Link
            to={{
              pathname: '/merchant/marketing',
              search: new URLSearchParams({
                tab: 'birthday',
                ...(branch.selected ? { branch: branch.selected } : {}),
              }).toString(),
            }}
          >
            {t('marketingOwner.birthdayManage')}
          </Link>
        </Button>
      </div>
      <QuerySection query={schedule}>
        {(data) => (
          <div className="grid gap-1 text-sm">
            <p>
              {t(data?.enabled ? 'marketingOwner.birthdayActive' : 'marketingOwner.birthdayPaused')}
            </p>
            {data?.next_run_at && (
              <p>
                {t('marketingOwner.birthdayNext', {
                  time: formatDate(data.next_run_at, language, true),
                })}
              </p>
            )}
            {data?.last_execution && (
              <p>
                {t('marketingOwner.birthdayLast', {
                  time: formatDate(
                    data.last_execution.started_at ?? data.last_execution.created_at,
                    language,
                    true,
                  ),
                })}
                {' · '}
                {(['accepted', 'pending', 'skipped', 'failed'] as const)
                  .map(
                    (key) =>
                      `${t(`marketingOwner.${key}`)} ${formatInteger((data.last_execution?.apple?.[key] ?? 0) + (data.last_execution?.google?.[key] ?? 0), language)}`,
                  )
                  .join(' · ')}
              </p>
            )}
          </div>
        )}
      </QuerySection>
    </div>
  )
}

export function BirthdaySettings() {
  const query = useBirthdaySchedule()
  return (
    <QuerySection query={query}>{(settings) => <BirthdayForm settings={settings} />}</QuerySection>
  )
}

function BirthdayForm({ settings }: { settings: Settings | null }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const entitlement = useOwnerEntitlement()
  const policy = useMarketingPolicy()
  const form = useValidatedForm(schema, draft(settings))
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError>()
  const lock = useSubmissionLock()
  const { errors, isDirty } = form.formState
  const editable = hasCoverage(entitlement.data?.status)
  const provider = form.watch('delivery_provider')
  const blocked =
    policy.data &&
    (!policy.data.marketing_enabled ||
      (provider === 'APPLE'
        ? policy.data.apple_delivery_blocker
        : provider === 'GOOGLE'
          ? policy.data.google_delivery_blocker
          : policy.data.apple_delivery_blocker && policy.data.google_delivery_blocker))
  return (
    <section className="workspace-panel grid gap-3">
      <h2 className="text-lg font-semibold">{t('marketingOwner.birthdayTitle')}</h2>
      <p className="text-sm text-muted-foreground">{t('marketingOwner.birthdayHelp')}</p>
      {blocked && (
        <p role="status" className="text-sm text-muted-foreground">
          {t('marketingOwner.birthdayDeliveryUnavailable')}
        </p>
      )}
      <UnsavedChanges dirty={isDirty} pending={pending} watchSearch />
      <form
        noValidate
        className="grid gap-3"
        onSubmit={form.handleSubmit((values) =>
          lock(async () => {
            setPending(true)
            setError(undefined)
            try {
              const { title_ar, title_en, ...configuration } = values
              const data: Settings = {
                ...configuration,
                days_before: Number(values.days_before),
                ...(title_ar && { title_ar }),
                ...(title_en && { title_en }),
              }
              const saved = await api.request<Schedule>(path, { method: 'PUT', data })
              cache.setQueryData([...api.key, 'marketing', 'birthday'], saved)
              form.reset(draft(saved))
              toast.success(t('marketingOwner.birthdaySaved'))
            } catch (cause) {
              const issue = normalizeApiError(cause)
              if (
                issue.kind !== 'cancelled' &&
                !mapFieldErrors(
                  issue,
                  ['days_before', 'local_time', 'message_ar', 'message_en', 'title_ar', 'title_en'],
                  form.setError,
                )
              )
                setError(issue)
            } finally {
              setPending(false)
            }
          }),
        )}
      >
        <fieldset className="grid min-w-0 gap-3" disabled={!editable || pending}>
          <label className="flex min-h-11 items-center gap-2 font-medium">
            <input type="checkbox" {...form.register('enabled')} />
            {t('marketingOwner.birthdayEnabled')}
          </label>
          <DeliverySelect
            value={provider}
            change={(value) => form.setValue('delivery_provider', value, { shouldDirty: true })}
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <TextField
              label={t('marketingOwner.birthdayDays')}
              field={form.register('days_before')}
              error={errors.days_before?.message}
              required
              dir="ltr"
              inputMode="numeric"
            />
            <TextField
              label={t('marketingOwner.birthdayTime')}
              field={form.register('local_time')}
              error={errors.local_time?.message}
              required
              type="time"
            />
            <TextField
              label={t('marketingOwner.birthdayTitleAr')}
              field={form.register('title_ar')}
              error={errors.title_ar?.message}
            />
            <TextField
              label={t('marketingOwner.birthdayTitleEn')}
              field={form.register('title_en')}
              error={errors.title_en?.message}
              dir="ltr"
            />
            <TextField
              label={t('marketingOwner.birthdayMessageAr')}
              field={form.register('message_ar')}
              error={errors.message_ar?.message}
              required
              multiline
            />
            <TextField
              label={t('marketingOwner.birthdayMessageEn')}
              field={form.register('message_en')}
              error={errors.message_en?.message}
              required
              multiline
              dir="ltr"
            />
          </div>
        </fieldset>
        <FormFailure error={error} />
        <LoadingButton
          className="justify-self-start"
          type="submit"
          pending={pending}
          disabled={!editable || !isDirty}
        >
          {t('marketingOwner.birthdaySave')}
        </LoadingButton>
      </form>
    </section>
  )
}
