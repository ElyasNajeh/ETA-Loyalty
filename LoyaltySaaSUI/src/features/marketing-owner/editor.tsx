import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useWatch, type UseFormSetValue } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useOutletContext, useParams } from 'react-router'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { EntityPicker } from '@/components/shared/entity-picker'
import { ListSelect } from '@/components/shared/list-controls'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { validEntityId } from '@/features/auth/contracts'
import { FormFailure } from '@/features/auth/form-controls'
import {
  branchName,
  hasCoverage,
  useOwnerApi,
  useOwnerBranch,
  useOwnerEntitlement,
  type Schema,
} from '@/features/merchant-workspace/api'
import { BranchChoices } from '@/features/merchant-workspace/branch-selector'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { businessText, formatDate } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import {
  deliveryAvailability,
  deliveryProviders,
  type CampaignDetail,
  useMarketingPolicy,
} from './api'
import { AudienceCounts, MessagePreview } from './preview'
import { DeliverySelect } from './delivery'

const steps = ['details', 'audience', 'delivery', 'review'] as const
const segments = [
  'all',
  'new',
  'inactive',
  'visits',
  'reward',
  'birthday',
  'custom',
  'selected',
] as const
const birthdayTypes = ['TODAY', 'THIS_WEEK', 'THIS_MONTH', 'UPCOMING'] as const
const textField = (limit: number) =>
  z
    .string()
    .check(
      z.trim(),
      z.minLength(1, 'validation.required'),
      z.maxLength(limit, 'validation.invalid'),
    )
const contentFields = ['name', 'title_ar', 'title_en', 'message_ar', 'message_en', 'link'] as const
const dateInput = z.union([z.literal(''), z.iso.date()], 'validation.invalid')
const optionalNumber = (limit: number) =>
  z
    .string()
    .check(
      z.refine(
        (value) => !value || (/^[1-9][0-9]*$/.test(value) && Number(value) <= limit),
        'validation.invalid',
      ),
    )
const schema = z
  .object({
    name: textField(120),
    title_ar: textField(80),
    title_en: textField(80),
    message_ar: textField(500),
    message_en: textField(500),
    link: z.string().check(
      z.trim(),
      z.refine((value) => {
        if (!value) return true
        try {
          const url = new URL(value)
          return (
            url.protocol === 'https:' &&
            !url.username &&
            !url.password &&
            !url.hash &&
            value.length <= 500
          )
        } catch {
          return false
        }
      }, 'marketingOwner.httpsLink'),
    ),
    segment: z.enum(segments),
    branches: z.array(z.uuid()).check(z.maxLength(50, 'validation.invalid')),
    customers: z.array(z.uuid()).check(z.maxLength(500, 'validation.invalid')),
    registered_from: dateInput,
    registered_to: dateInput,
    activity_from: dateInput,
    inactive_since: dateInput,
    minimum_visits: optionalNumber(1000000),
    minimum_points: z
      .string()
      .check(
        z.refine(
          (value) =>
            !value || (/^(0|[1-9]\d{0,18})$/.test(value) && BigInt(value) <= 9223372036854775807n),
          'validation.invalid',
        ),
      ),
    eligible_reward_id: z.string(),
    birthday: z.enum(['', ...birthdayTypes]),
    upcoming_days: optionalNumber(366),
    timing: z.enum(['immediate', 'scheduled']),
    delivery_provider: z.enum(deliveryProviders),
    scheduled: z.string(),
  })
  .check(
    z.superRefine((draft, ctx) => {
      const required = {
        new: 'registered_from',
        inactive: 'inactive_since',
        visits: 'minimum_visits',
        reward: 'eligible_reward_id',
        birthday: 'birthday',
      } as const
      const field =
        draft.segment === 'all' || draft.segment === 'custom' || draft.segment === 'selected'
          ? undefined
          : required[draft.segment]
      if (field && !draft[field])
        ctx.addIssue({ code: 'custom', path: [field], message: 'validation.required' })
      if (draft.segment === 'selected' && !draft.customers.length)
        ctx.addIssue({ code: 'custom', path: ['customers'], message: 'validation.required' })
      if (
        (draft.segment === 'birthday' || draft.segment === 'custom') &&
        draft.birthday === 'UPCOMING' &&
        !draft.upcoming_days
      )
        ctx.addIssue({ code: 'custom', path: ['upcoming_days'], message: 'validation.required' })
      if (
        draft.segment === 'custom' &&
        draft.registered_to &&
        draft.registered_from > draft.registered_to
      )
        ctx.addIssue({ code: 'custom', path: ['registered_to'], message: 'validation.invalid' })
      if (draft.segment === 'custom' && draft.activity_from && draft.inactive_since)
        ctx.addIssue({
          code: 'custom',
          path: ['inactive_since'],
          message: 'marketingOwner.exclusiveActivity',
        })
      if (draft.timing === 'scheduled' && !(Date.parse(draft.scheduled) > Date.now()))
        ctx.addIssue({ code: 'custom', path: ['scheduled'], message: 'marketingOwner.future' })
    }),
  )
type Draft = z.input<typeof schema>
type Input = Schema['CampaignInput']
type Audience = Schema['AudienceInput']
const audienceFields = [
  'segment',
  'branches',
  'customers',
  'registered_from',
  'registered_to',
  'activity_from',
  'inactive_since',
  'minimum_visits',
  'minimum_points',
  'eligible_reward_id',
  'birthday',
  'upcoming_days',
] as const

function defaultDraft(
  campaign: CampaignDetail | undefined,
  branch?: string,
  customer?: string,
): Draft {
  const filters = campaign?.audience_filters
  return {
    name: campaign?.name ?? campaign?.title ?? '',
    title_ar: campaign?.title_ar ?? '',
    title_en: campaign?.title_en ?? campaign?.title ?? '',
    message_ar: campaign?.message_ar ?? '',
    message_en: campaign?.message_en ?? campaign?.message ?? '',
    link: campaign?.link ?? '',
    segment:
      customer || campaign?.target_type === 'SELECTED_CUSTOMERS'
        ? 'selected'
        : filters
          ? 'custom'
          : 'all',
    branches:
      filters?.branch_ids ??
      (campaign?.target_branch_id
        ? [campaign.target_branch_id]
        : branch && !campaign
          ? [branch]
          : []),
    customers: campaign?.selected_customer_ids ?? (customer ? [customer] : []),
    registered_from: filters?.registered_from ?? '',
    registered_to: filters?.registered_to ?? '',
    activity_from: filters?.activity_from ?? '',
    inactive_since: filters?.inactive_since ?? '',
    minimum_visits: String(filters?.minimum_visits ?? ''),
    minimum_points: String(filters?.minimum_points ?? ''),
    eligible_reward_id: filters?.eligible_reward_id ?? '',
    birthday: filters?.birthday ?? '',
    upcoming_days: String(filters?.upcoming_days ?? ''),
    timing: 'immediate',
    delivery_provider: campaign?.delivery_provider ?? 'GOOGLE',
    scheduled: '',
  }
}
function audience(draft: Draft): Audience {
  const custom = draft.segment === 'custom'
  const birthday = custom || draft.segment === 'birthday' ? draft.birthday || undefined : undefined
  const filters: NonNullable<Audience['audience_filters']> = {
    branch_ids: draft.branches,
    registered_from:
      custom || draft.segment === 'new' ? draft.registered_from || undefined : undefined,
    registered_to: custom ? draft.registered_to || undefined : undefined,
    activity_from: custom ? draft.activity_from || undefined : undefined,
    inactive_since:
      custom || draft.segment === 'inactive' ? draft.inactive_since || undefined : undefined,
    minimum_visits:
      (custom || draft.segment === 'visits') && draft.minimum_visits
        ? Number(draft.minimum_visits)
        : undefined,
    minimum_points: custom ? draft.minimum_points || undefined : undefined,
    eligible_reward_id:
      custom || draft.segment === 'reward' ? draft.eligible_reward_id || undefined : undefined,
    birthday,
    upcoming_days: birthday === 'UPCOMING' ? Number(draft.upcoming_days) : undefined,
  }
  return {
    target_type: draft.segment === 'selected' ? 'SELECTED_CUSTOMERS' : 'ALL_CUSTOMERS',
    selected_customer_ids: draft.segment === 'selected' ? draft.customers : [],
    audience_filters: filters,
  }
}

export function Component() {
  const api = useOwnerApi()
  const { id } = useParams()
  const { search } = useLocation()
  const branch = useOwnerBranch()
  const coverage = useOwnerEntitlement()
  const { t } = useTranslation()
  const customer = new URLSearchParams(search).get('customer') ?? undefined
  const detail = useQuery<CampaignDetail, ApiError>({
    queryKey: [...api.key, 'marketing', 'campaign', id],
    queryFn: ({ signal }) => api.request(`/my/marketing/campaigns/${id}`, { signal }),
    enabled: validEntityId(id),
  })
  if (branch.invalid || (id && !validEntityId(id)))
    return <p role="alert">{t('feedback.notFoundTitle')}</p>
  return (
    <QuerySection query={coverage}>
      {(state) =>
        !hasCoverage(state.status) ? (
          <p>{t('owner.readOnly')}</p>
        ) : id ? (
          <QuerySection query={detail}>
            {(campaign) =>
              campaign.status === 'DRAFT' ? (
                <Editor key={campaign.id} campaign={campaign} branchId={branch.branchId} />
              ) : (
                <p>{t('marketingOwner.draftOnly')}</p>
              )
            }
          </QuerySection>
        ) : (
          <Editor
            branchId={branch.branchId}
            customer={validEntityId(customer) ? customer : undefined}
          />
        )
      }
    </QuerySection>
  )
}

function Editor({
  campaign,
  branchId,
  customer,
}: {
  campaign?: CampaignDetail
  branchId?: string
  customer?: string
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branding = useOutletContext<WorkspaceBranding>()
  const { search } = useLocation()
  const cache = useQueryClient()
  const navigate = useNavigate()
  const policy = useMarketingPolicy()
  const form = useValidatedForm(schema, defaultDraft(campaign, branchId, customer))
  const values = useWatch({ control: form.control })
  const [step, setStep] = useState(0)
  const [persisted, setPersisted] = useState(campaign?.id)
  const [saved, setSaved] = useState<string>()
  const [blockedCreate, setBlockedCreate] = useState(false)
  const [confirm, setConfirm] = useState<Draft>()
  const [review, setReview] = useState<Audience>()
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState<ApiError>()
  const [submitKey, setSubmitKey] = useState<string>()
  const heading = useRef<HTMLHeadingElement>(null)
  const lock = useSubmissionLock()
  const filters = new URLSearchParams(search)
  filters.delete('customer')
  filters.set('tab', 'campaigns')
  const returnPath = { pathname: '/merchant/marketing', search: filters.toString() }
  const entitlement = useOwnerEntitlement()
  const preview = useQuery<Schema['AudiencePreview'], ApiError>({
    queryKey: [...api.key, 'marketing', 'audience', review],
    queryFn: ({ signal }) =>
      api.request('/my/marketing/audience/preview', { method: 'POST', data: review, signal }),
    enabled: Boolean(review && step >= 1),
    retry: false,
    gcTime: 0,
  })
  useEffect(() => {
    if (saved)
      void navigate({ pathname: `/merchant/marketing/${saved}`, search }, { replace: true })
  }, [saved, search, navigate])

  function go(next: number) {
    setStep(next)
    queueMicrotask(() => heading.current?.focus())
  }
  const audienceReviewed =
    review && JSON.stringify(review) === JSON.stringify(audience(form.getValues()))
  const channels = deliveryAvailability(
    values.delivery_provider ?? 'GOOGLE',
    policy.data,
    preview.data,
  )
  const sendReason = !entitlement.data
    ? 'checkingCoverage'
    : !hasCoverage(entitlement.data.status)
      ? 'coverageRequired'
      : !audienceReviewed || preview.isFetching || preview.isError
        ? 'reviewAudienceAgain'
        : values.timing === 'scheduled' && form.formState.errors.scheduled
          ? 'future'
          : values.timing !== 'scheduled' && policy.data?.remaining_today === 0
            ? 'allowanceExhausted'
            : channels.every(({ reason }) => reason)
              ? 'chooseAvailableProvider'
              : undefined
  const draftErrors = form.formState.errors
  const previewLanguage = api.language
  const localizedTitle = previewLanguage === 'ar' ? values.title_ar : values.title_en
  const localizedMessage = previewLanguage === 'ar' ? values.message_ar : values.message_en
  const setValue: UseFormSetValue<Draft> = (key, value) =>
    form.setValue(key, value, { shouldDirty: true, shouldValidate: true })
  async function save(draft: Draft, send: boolean) {
    await lock(async () => {
      setFailure(undefined)
      setPending(true)
      let id = persisted
      try {
        const payload: Input = {
          ...audience(draft),
          name: draft.name,
          title_ar: draft.title_ar,
          title_en: draft.title_en,
          message_ar: draft.message_ar,
          message_en: draft.message_en,
          delivery_provider: draft.delivery_provider,
          link: draft.link || null,
        }
        if (!submitKey) {
          const result = await api.request<CampaignDetail>(
            id ? `/my/marketing/campaigns/${id}` : '/my/marketing/campaigns',
            { method: id ? 'PUT' : 'POST', data: payload },
          )
          id = result.id
          setPersisted(id)
        }
        if (send) {
          const executionKey = submitKey ?? crypto.randomUUID()
          setSubmitKey(executionKey)
          await api.request(`/my/marketing/campaigns/${id}/submit`, {
            method: 'POST',
            data: {
              idempotency_key: executionKey,
              scheduled_at:
                draft.timing === 'scheduled' ? new Date(draft.scheduled).toISOString() : null,
            },
          })
        }
        void cache.invalidateQueries({ queryKey: [...api.key, 'marketing'] })
        void cache.invalidateQueries({ queryKey: [...api.key, 'analytics', 'marketing'] })
        toast.success(t(send ? 'marketingOwner.queued' : 'marketingOwner.saved'))
        if (id) setSaved(id)
      } catch (cause) {
        const error = normalizeApiError(cause)
        if (
          !id &&
          error.kind !== 'cancelled' &&
          (error.kind !== 'http' || (error.info.status ?? 0) >= 500)
        )
          setBlockedCreate(true)
        if (
          error.kind === 'http' &&
          error.info.status &&
          [403, 422, 429].includes(error.info.status)
        )
          setSubmitKey(undefined)
        if (error.kind !== 'cancelled') {
          if (mapFieldErrors(error, contentFields, form.setError)) go(0)
          else setFailure(error)
        }
      } finally {
        setPending(false)
      }
    })
  }
  return (
    <div className="grid min-w-0 gap-4">
      <Link className="text-link underline" to={returnPath}>
        {t('marketingOwner.tab.campaigns')}
      </Link>
      <h1 className="text-2xl font-bold">
        {t(campaign ? 'marketingOwner.edit' : 'marketingOwner.create')}
      </h1>
      <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {steps.map((item, index) => (
          <li key={item}>
            <Button
              variant={index === step ? 'primary' : 'outline'}
              className="w-full whitespace-normal"
              aria-current={index === step ? 'step' : undefined}
              disabled={index > step || pending || Boolean(submitKey)}
              onClick={() => go(index)}
            >
              {index < step ? '✓ ' : ''}
              {t(`marketingOwner.step.${item}`)}
            </Button>
          </li>
        ))}
      </ol>
      <UnsavedChanges
        dirty={!saved && (form.formState.isDirty || pending)}
        pending={pending}
        watchSearch
      />
      <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <form
          className="workspace-panel grid min-w-0 gap-4"
          noValidate
          onSubmit={(event) => {
            event.preventDefault()
            if (step === 3) return
            const fields =
              step === 0
                ? contentFields
                : step === 1
                  ? audienceFields
                  : (['timing', 'scheduled'] as const)
            void form.trigger(fields, { shouldFocus: true }).then((valid) => {
              if (!valid) return
              if (step === 2) setReview(audience(form.getValues()))
              go(step + 1)
            })
          }}
        >
          <h2 className="font-semibold" ref={heading} tabIndex={-1}>
            {t(`marketingOwner.step.${steps[step]}`)}
          </h2>
          <fieldset disabled={pending || Boolean(submitKey)} className="grid min-w-0 gap-3">
            {step === 0 &&
              contentFields.map((key) => (
                <TextField
                  key={key}
                  label={t(`marketingOwner.field.${key}`)}
                  field={form.register(key)}
                  required={key !== 'link'}
                  multiline={key.startsWith('message')}
                  error={draftErrors[key]?.message}
                />
              ))}
            {step === 1 && (
              <>
                <ListSelect
                  label={t('marketingOwner.segmentLabel')}
                  value={values.segment ?? 'all'}
                  options={segments.map((segment) => [
                    segment,
                    t(`marketingOwner.segment.${segment}`),
                  ])}
                  onChange={(value) => {
                    const segment = segments.find((item) => item === value)
                    if (segment) setValue('segment', segment)
                  }}
                />
                <details className="rounded-lg border border-border p-2">
                  <summary className="cursor-pointer p-2">
                    {t('marketingOwner.branches')} ·{' '}
                    {(values.branches ?? []).length || t('workspace.allBranches')}
                  </summary>
                  <BranchChoices
                    value=""
                    operational
                    onChange={(id) => {
                      const current = values.branches ?? []
                      setValue('branches', current.includes(id) ? current : [...current, id])
                    }}
                  />
                  <ul className="grid gap-1">
                    {(values.branches ?? []).map((id) => (
                      <li key={id}>
                        <SelectionBranch
                          id={id}
                          remove={() =>
                            setValue(
                              'branches',
                              (values.branches ?? []).filter((current) => current !== id),
                            )
                          }
                        />
                      </li>
                    ))}
                  </ul>
                </details>
                {values.segment === 'selected' && (
                  <EntityPicker<Schema['CustomerListRow']>
                    title={t('owner.customerSearch')}
                    scope={[...api.key, 'marketing', 'customers', branchId]}
                    selected={values.customers ?? []}
                    load={(params, signal) =>
                      api.request('/my/customers', {
                        signal,
                        params: { ...params, registration_branch_id: branchId, is_active: true },
                      })
                    }
                    display={(row) => row.full_name}
                    pick={(row) => {
                      const current = values.customers ?? []
                      setValue(
                        'customers',
                        current.includes(row.id)
                          ? current.filter((id) => id !== row.id)
                          : [...current, row.id],
                      )
                    }}
                  />
                )}
                {(values.segment === 'birthday' || values.segment === 'custom') && (
                  <ListSelect
                    label={t('marketingOwner.birthday')}
                    value={values.birthday ?? ''}
                    options={[
                      ['', t('marketingOwner.anyBirthday')],
                      ...birthdayTypes.map((value): [string, string] => [
                        value,
                        t(`marketingOwner.birthdayType.${value}`),
                      ]),
                    ]}
                    onChange={(value) =>
                      setValue('birthday', birthdayTypes.find((item) => item === value) ?? '')
                    }
                  />
                )}
                {(values.segment === 'reward' || values.segment === 'custom') && (
                  <details
                    open={values.segment === 'reward'}
                    className="rounded-lg border border-border p-2"
                  >
                    <summary className="cursor-pointer p-2">
                      {t('marketingOwner.eligibleReward')}
                    </summary>
                    <EntityPicker<Schema['RewardResponse']>
                      title={t('owner.rewardSearch')}
                      scope={[...api.key, 'marketing', 'eligible-rewards']}
                      selected={values.eligible_reward_id ? [values.eligible_reward_id] : []}
                      load={(params, signal) =>
                        api.request('/my/rewards', {
                          signal,
                          params: { ...params, is_active: true },
                        })
                      }
                      display={(reward) =>
                        businessText(
                          { ar: reward.name_ar, en: reward.name_en, legacy: reward.name },
                          api.language,
                        )?.text ?? reward.name
                      }
                      pick={(reward) =>
                        setValue(
                          'eligible_reward_id',
                          values.eligible_reward_id === reward.id ? '' : reward.id,
                        )
                      }
                    />
                  </details>
                )}
                {(
                  [
                    'registered_from',
                    'registered_to',
                    'activity_from',
                    'inactive_since',
                    'minimum_visits',
                    'minimum_points',
                    'upcoming_days',
                  ] as const
                )
                  .filter((key) =>
                    key === 'upcoming_days'
                      ? values.birthday === 'UPCOMING'
                      : values.segment === 'custom'
                        ? true
                        : (values.segment === 'new' && key === 'registered_from') ||
                          (values.segment === 'inactive' && key === 'inactive_since') ||
                          (values.segment === 'visits' && key === 'minimum_visits'),
                  )
                  .map((key) => (
                    <TextField
                      key={key}
                      type={key.startsWith('minimum') || key === 'upcoming_days' ? 'text' : 'date'}
                      inputMode={
                        key.startsWith('minimum') || key === 'upcoming_days' ? 'numeric' : undefined
                      }
                      dir="ltr"
                      label={t(
                        key === 'minimum_points' && api.programType === 'STAMPS'
                          ? 'marketingOwner.field.minimum_stamps'
                          : `marketingOwner.field.${key}`,
                      )}
                      field={form.register(key)}
                      error={draftErrors[key]?.message}
                    />
                  ))}
                {(['branches', 'customers', 'birthday', 'eligible_reward_id'] as const).map(
                  (key) =>
                    draftErrors[key]?.message && (
                      <p key={key} role="alert" className="text-danger text-sm">
                        {t(draftErrors[key].message)}
                      </p>
                    ),
                )}
                <p className="text-sm text-muted-foreground">{t('marketingOwner.eligibility')}</p>
                <LoadingButton
                  variant="outline"
                  pending={preview.isFetching && Boolean(audienceReviewed)}
                  onClick={() => {
                    void form.trigger(audienceFields, { shouldFocus: true }).then((valid) => {
                      if (!valid) return
                      if (audienceReviewed) void preview.refetch()
                      else setReview(audience(form.getValues()))
                    })
                  }}
                >
                  {t('marketingOwner.estimateAudience')}
                </LoadingButton>
                {audienceReviewed && (
                  <QuerySection query={preview}>
                    {(data) => <AudienceCounts data={data} language={api.language} />}
                  </QuerySection>
                )}
              </>
            )}
            {step === 2 && (
              <>
                <p className="font-semibold">Google Wallet</p>
                <ListSelect
                  label={t('marketingOwner.timing')}
                  value={values.timing ?? 'immediate'}
                  options={[
                    ['immediate', t('marketingOwner.immediate')],
                    ['scheduled', t('marketingOwner.schedule')],
                  ]}
                  onChange={(value) =>
                    setValue('timing', value === 'scheduled' ? 'scheduled' : 'immediate')
                  }
                />
                {values.timing === 'scheduled' && (
                  <TextField
                    label={t('marketingOwner.localTime')}
                    field={form.register('scheduled')}
                    type="datetime-local"
                    error={draftErrors.scheduled?.message}
                    required
                  />
                )}
                <DeliverySelect
                  value={values.delivery_provider}
                  change={(value) => setValue('delivery_provider', value)}
                />
              </>
            )}
          </fieldset>
          {step === 3 && (
            <>
              <p>
                {t(`marketingOwner.segment.${values.segment ?? 'all'}`)} ·{' '}
                {t(`marketingOwner.provider.${values.delivery_provider ?? 'GOOGLE'}`)}
              </p>
              <p>
                {values.timing === 'scheduled' && values.scheduled
                  ? formatDate(new Date(values.scheduled).toISOString(), api.language, true)
                  : t('marketingOwner.immediate')}
              </p>
              {(values.branches ?? []).length > 0 && (
                <ul>
                  {(values.branches ?? []).map((id) => (
                    <li key={id}>
                      <SelectionBranch id={id} />
                    </li>
                  ))}
                </ul>
              )}
              <QuerySection query={preview}>
                {(data) => <AudienceCounts data={data} language={api.language} />}
              </QuerySection>
              <p className="text-sm text-muted-foreground">{t('marketingOwner.eligibility')}</p>
              <div role="status" className="grid gap-1 text-sm text-muted-foreground">
                {channels.map(
                  ({ channel, reason }) =>
                    reason && (
                      <p key={channel}>
                        {t(`marketingOwner.provider.${channel}`)} · {t(`marketingOwner.${reason}`)}
                      </p>
                    ),
                )}
                {sendReason && <p>{t(`marketingOwner.${sendReason}`)}</p>}
              </div>
            </>
          )}
          <FormFailure error={failure} />
          {blockedCreate && <p role="alert">{t('marketingOwner.uncertain')}</p>}
          <footer className="flex flex-wrap gap-2">
            {step > 0 && (
              <Button
                variant="outline"
                disabled={pending || Boolean(submitKey)}
                onClick={() => go(step - 1)}
              >
                {t('owner.previous')}
              </Button>
            )}
            {step < 3 ? (
              <Button type="submit">{t('owner.next')}</Button>
            ) : (
              <>
                <LoadingButton
                  variant="outline"
                  pending={pending}
                  disabled={blockedCreate || Boolean(submitKey)}
                  onClick={() => void form.handleSubmit((draft) => save(draft, false))()}
                >
                  {t('marketingOwner.saveDraft')}
                </LoadingButton>
                <LoadingButton
                  pending={pending}
                  disabled={blockedCreate || Boolean(sendReason)}
                  onClick={() => void form.handleSubmit(setConfirm)()}
                >
                  {t('marketingOwner.reviewSend')}
                </LoadingButton>
              </>
            )}
          </footer>
        </form>
        <MessagePreview
          merchant={branding?.merchantName ?? t('workspace.merchant')}
          title={localizedTitle ?? ''}
          message={localizedMessage ?? ''}
          delivery={values.delivery_provider}
        />
      </div>
      {confirm && (
        <ConfirmDialog
          open
          title={t('marketingOwner.reviewSend')}
          description={t(
            sendReason ? `marketingOwner.${sendReason}` : 'marketingOwner.confirmSend',
          )}
          confirmLabel={t('marketingOwner.confirm')}
          confirmDisabled={Boolean(sendReason)}
          onCancel={() => setConfirm(undefined)}
          onConfirm={() => {
            const data = confirm
            setConfirm(undefined)
            if (!sendReason)
              void form.trigger('scheduled').then((valid) => {
                if (valid) void save(data, true)
              })
          }}
        />
      )}
    </div>
  )
}

function SelectionBranch({ id, remove }: { id: string; remove?: () => void }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const query = useQuery<Schema['PaginatedResponse_OwnerBranchSubscription_'], ApiError>({
    queryKey: [...api.key, 'marketing', 'branch-title', id],
    queryFn: ({ signal }) =>
      api.request('/my/subscription/branches', { signal, params: { branch_id: id, page_size: 1 } }),
  })
  const branch = query.data?.items[0]
  return (
    <div className="flex flex-wrap items-center gap-2">
      <bdi>{branch ? branchName(branch, api.language) : t('owner.branch')}</bdi>
      {remove && (
        <Button variant="ghost" onClick={remove}>
          {t('manage.removeSelection')}
        </Button>
      )}
    </div>
  )
}
