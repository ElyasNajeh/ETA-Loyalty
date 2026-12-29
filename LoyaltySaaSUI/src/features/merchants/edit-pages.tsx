import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Controller } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { toast } from 'sonner'
import { AsyncContent } from '@/components/shared/async-content'
import { ImageUpload } from '@/components/shared/image-upload'
import { LoadingButton } from '@/components/shared/loading-button'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { useRetrySeconds } from '@/features/auth/use-retry-seconds'
import { branchBillingPath } from '@/features/subscriptions/api'
import { ApiError, normalizeApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import {
  branchApi,
  merchantApi,
  merchantPath,
  useMerchant,
  useMerchantsApi,
  validId,
  type Branch,
  type BranchPatch,
  type Merchant,
} from './api'
import { BranchInputs, MerchantInputs, WorkingHoursEditor } from './form-fields'
import {
  branchDefaults,
  branchFields,
  branchPayload,
  branchSchema,
  editBranchSchema,
  editMerchantSchema,
  merchantChanges,
  merchantFields,
  type BranchFields,
  type MerchantFields,
} from './forms'
import { StatusAction } from './presentation'

const merchantKeys = [
  'name_ar',
  'name_en',
  'business_type_ar',
  'business_type_en',
  'description_ar',
  'description_en',
  'slug',
  'phone',
  'email',
] as const
const branchKeys = [
  'name_ar',
  'name_en',
  'address_ar',
  'address_en',
  'phone',
  'latitude',
  'longitude',
  'working_hours',
] as const

export function EditMerchant() {
  const { t } = useTranslation()
  const { merchantId = '' } = useParams()
  const query = useMerchant(merchantId)
  if (query.error && !query.data)
    return (
      <AsyncContent
        state="error"
        title={t('feedback.errorTitle')}
        description={t('feedback.errorDescription')}
        error={query.error}
        retry={() => void query.refetch()}
      />
    )
  return query.data ? (
    <MerchantEditor key={merchantId} merchant={query.data} />
  ) : (
    <AsyncContent state="loading" />
  )
}

export function MerchantEditor({
  merchant,
  owner = false,
  returnTo = merchantPath(merchant.id),
  readOnly = false,
}: {
  merchant: Merchant
  owner?: boolean
  returnTo?: string
  readOnly?: boolean
}) {
  const { t } = useTranslation()
  const api = useMerchantsApi()
  const cache = useQueryClient()
  const [baseline, setBaseline] = useState(() => merchantFields(merchant))
  const [selected, setSelected] = useState<File | null>(null)
  const [error, setError] = useState<ApiError>()
  const [logoError, setLogoError] = useState(false)
  const form = useValidatedForm(editMerchantSchema(baseline), baseline)
  const { errors, isDirty, isSubmitting } = form.formState
  const wait = useRetrySeconds(error?.info.retryAt)
  const lock = useSubmissionLock()

  function saved(value: Merchant) {
    const next = merchantFields(value)
    setBaseline(next)
    form.reset(next)
    if (owner) {
      cache.setQueryData(api.branding, (previous: Merchant | undefined) => ({
        ...previous,
        ...value,
      }))
    } else {
      cache.setQueryData(api.detail(merchant.id), value)
      void cache.invalidateQueries({ queryKey: api.lists })
    }
  }

  async function submit(values: MerchantFields) {
    if (wait || readOnly) return
    await lock(async () => {
      setError(undefined)
      setLogoError(false)
      const changes = merchantChanges(values, baseline)
      if (owner) delete changes.slug
      try {
        if (Object.keys(changes).length) {
          saved(
            await api.request<Merchant>(owner ? '/my/merchant' : merchantApi(merchant.id), {
              method: 'PATCH',
              data: changes,
            }),
          )
          toast.success(t('manage.merchantSaved'))
        }
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        if (issue.info.code === 'MERCHANT_SLUG_IN_USE')
          form.setError('slug', { message: issue.messageKey }, { shouldFocus: true })
        else if (!mapFieldErrors(issue, merchantKeys, form.setError)) setError(issue)
        return
      }
      if (selected) {
        try {
          const updated = await api.uploadLogo(merchant.id, selected, owner)
          saved(updated)
          setSelected(null)
          toast.success(t('manage.logoSaved'))
        } catch (failure) {
          const issue = normalizeApiError(failure)
          if (issue.kind !== 'cancelled') {
            setLogoError(true)
            setError(issue)
          }
        }
      }
    })
  }

  return (
    <section className="account-card grid gap-4">
      <h2 className="text-xl font-bold">{t('manage.editMerchant')}</h2>
      {(!baseline.name_ar ||
        !baseline.name_en ||
        !baseline.business_type_ar ||
        !baseline.business_type_en) && (
        <p className="text-sm text-muted-foreground">{t('manage.legacyTranslations')}</p>
      )}
      <UnsavedChanges
        dirty={isDirty || Boolean(selected)}
        pending={isSubmitting}
        watchSearch={owner}
      />
      <form noValidate className="grid gap-4" onSubmit={form.handleSubmit(submit)}>
        <fieldset disabled={readOnly} className="grid min-w-0 gap-4">
          <MerchantInputs
            showSlug={!owner}
            allowTranslation={!owner}
            read={(key) => form.getValues(key)}
            write={(key, value) =>
              form.setValue(key, value, { shouldDirty: true, shouldValidate: true })
            }
            legacy={
              !baseline.name_ar ||
              !baseline.name_en ||
              !baseline.business_type_ar ||
              !baseline.business_type_en
            }
            bind={(key) => ({ field: form.register(key), error: errors[key]?.message })}
          />
          <ImageUpload
            value={selected}
            disabled={isSubmitting}
            onChange={(file) => {
              setSelected(file)
              setLogoError(false)
              setError(undefined)
            }}
          />
        </fieldset>
        {logoError && <p className="text-sm text-muted-foreground">{t('manage.logoNotSaved')}</p>}
        <FormFailure error={error} wait={wait} />
        <div className="flex flex-wrap gap-2">
          <LoadingButton
            type="submit"
            pending={isSubmitting}
            disabled={readOnly || (!isDirty && !selected) || wait > 0}
          >
            {t(logoError ? 'manage.retryLogo' : 'actions.save')}
          </LoadingButton>
          <Button asChild variant="outline">
            <Link to={returnTo}>{t('actions.cancel')}</Link>
          </Button>
        </div>
      </form>
    </section>
  )
}

export function EditBranch() {
  const { t } = useTranslation()
  const { merchantId = '', branchId } = useParams()
  const api = useMerchantsApi()
  const query = useQuery<Branch, ApiError>({
    queryKey: api.branch(merchantId, branchId ?? ''),
    enabled: validId(merchantId) && validId(branchId),
    queryFn: ({ signal }) => api.request(branchApi(merchantId, branchId), { signal }),
  })
  if (!validId(merchantId) || (branchId !== undefined && !validId(branchId)))
    return (
      <AsyncContent
        state="error"
        title={t('feedback.notFoundTitle')}
        description={t('feedback.notFoundDescription')}
      />
    )
  if (!branchId) return <BranchEditor key={`${merchantId}/new`} merchantId={merchantId} />
  if (query.error)
    return (
      <AsyncContent
        state="error"
        title={t('feedback.errorTitle')}
        description={t('feedback.errorDescription')}
        error={query.error}
        retry={() => void query.refetch()}
      />
    )
  return query.data ? (
    <BranchEditor key={branchId} merchantId={merchantId} branch={query.data} />
  ) : (
    <AsyncContent state="loading" />
  )
}

function changesToBranch(values: BranchFields, original: BranchFields): BranchPatch {
  const payload = branchPayload(values)
  const changed = (key: keyof BranchFields) =>
    JSON.stringify(values[key]) !== JSON.stringify(original[key])
  return {
    ...(changed('name_ar') || changed('name_en')
      ? { name_ar: values.name_ar, name_en: values.name_en }
      : {}),
    ...(changed('address_ar') || changed('address_en')
      ? { address_ar: values.address_ar, address_en: values.address_en }
      : {}),
    ...(changed('phone') ? { phone: payload.phone } : {}),
    ...(changed('latitude') ? { latitude: payload.latitude } : {}),
    ...(changed('longitude') ? { longitude: payload.longitude } : {}),
    ...(changed('working_hours') ? { working_hours: payload.working_hours } : {}),
  }
}

export function BranchEditor({
  merchantId,
  branch,
  owner = false,
  returnTo = `${merchantPath(merchantId)}/branches`,
  readOnly = false,
  onSaved,
}: {
  merchantId: string
  branch?: Branch
  owner?: boolean
  returnTo?: string
  readOnly?: boolean
  onSaved?: (saved: Branch) => void
}) {
  const { t } = useTranslation()
  const api = useMerchantsApi()
  const cache = useQueryClient()
  const [baseline, setBaseline] = useState(() => (branch ? branchFields(branch) : branchDefaults))
  const [created, setCreated] = useState<string>()
  const [uncertain, setUncertain] = useState(false)
  const [error, setError] = useState<ApiError>()
  const form = useValidatedForm(branch ? editBranchSchema(baseline) : branchSchema, baseline)
  const { errors, isSubmitting, isDirty } = form.formState
  const wait = useRetrySeconds(error?.info.retryAt)
  const lock = useSubmissionLock()
  const path = returnTo

  async function submit(values: BranchFields) {
    if (wait || uncertain || created || readOnly || (owner && !branch)) return
    await lock(async () => {
      setError(undefined)
      try {
        const data = branch ? changesToBranch(values, baseline) : branchPayload(values)
        if (branch && !Object.keys(data).length) return
        const saved = await api.request<Branch>(
          owner ? `/my/branches/${branch?.id}` : branchApi(merchantId, branch?.id),
          {
            method: branch ? 'PATCH' : 'POST',
            data,
            params: branch ? undefined : { cover_trial: false },
          },
        )
        const next = branchFields(saved)
        setBaseline(next)
        form.reset(next)
        if (!owner) {
          cache.setQueryData(api.branch(merchantId, saved.id), saved)
          void cache.invalidateQueries({ queryKey: api.branches(merchantId) })
          void cache.invalidateQueries({ queryKey: [...api.detail(merchantId), 'subscription'] })
        }
        onSaved?.(saved)
        if (!branch) setCreated(saved.id)
        toast.success(t(branch ? 'manage.branchSaved' : 'manage.branchCreated'))
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        const fields = issue.info.fields?.map(({ field, code }) => ({
          field: field.startsWith('working_hours.') ? 'working_hours' : field,
          code,
        }))
        if (
          !mapFieldErrors(
            new ApiError(issue.kind, issue.messageKey, { ...issue.info, fields }),
            branchKeys,
            form.setError,
          )
        )
          setError(issue)
        if (!branch && (issue.kind !== 'http' || (issue.info.status ?? 0) >= 500))
          setUncertain(true)
      }
    })
  }

  if (created)
    return (
      <section className="account-card grid gap-3">
        <h2 className="text-xl font-bold">{t('manage.branchCreated')}</h2>
        <p>{t('manage.branchCreatedUncovered')}</p>
        <div className="flex flex-wrap gap-2">
          <Button asChild>
            <Link to={branchBillingPath(merchantId, created)}>
              {t('manage.reviewBranchUpgrade')}
            </Link>
          </Button>
          <Button asChild variant="outline">
            <Link to={path}>{t('manage.branches')}</Link>
          </Button>
        </div>
      </section>
    )
  return (
    <section className="account-card grid gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xl font-bold">
          {t(branch ? 'manage.editBranch' : 'manage.addBranch')}
        </h2>
        {branch && !owner && (
          <StatusAction
            scope="branch"
            active={branch.is_active}
            onChange={async (is_active) => {
              const updated = await api.request<Branch>(
                `${branchApi(merchantId, branch.id)}/status`,
                { method: 'PUT', data: { is_active } },
              )
              cache.setQueryData(api.branch(merchantId, branch.id), updated)
              await cache.invalidateQueries({ queryKey: api.branches(merchantId) })
            }}
          />
        )}
      </div>
      {!owner && <p className="text-sm text-muted-foreground">{t('manage.branchCoverageHelp')}</p>}
      <UnsavedChanges dirty={isDirty} pending={isSubmitting} />
      <form className="grid gap-4" noValidate onSubmit={form.handleSubmit(submit)}>
        <fieldset disabled={readOnly} className="grid min-w-0 gap-4">
          <BranchInputs
            allowTranslation={!owner}
            read={(key) => form.getValues(key)}
            write={(key, value) =>
              form.setValue(key, value, { shouldDirty: true, shouldValidate: true })
            }
            legacy={Boolean(
              branch &&
              (!baseline.name_ar ||
                !baseline.name_en ||
                !baseline.address_ar ||
                !baseline.address_en),
            )}
            bind={(key) => ({ field: form.register(key), error: errors[key]?.message })}
          />
          <Controller
            control={form.control}
            name="working_hours"
            render={({ field, fieldState }) => (
              <WorkingHoursEditor
                value={field.value}
                onChange={field.onChange}
                onBlur={field.onBlur}
                focusRef={field.ref}
                error={fieldState.error?.message}
              />
            )}
          />
        </fieldset>
        <FormFailure error={error} wait={wait} />
        {uncertain && (
          <p className="text-sm text-muted-foreground" role="status">
            {t('manage.branchUncertain')}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <LoadingButton
            type="submit"
            pending={isSubmitting}
            disabled={readOnly || uncertain || (Boolean(branch) && !isDirty) || wait > 0}
          >
            {t(branch ? 'actions.save' : 'manage.addBranch')}
          </LoadingButton>
          <Button asChild variant="outline">
            <Link to={path}>{t(uncertain ? 'manage.branches' : 'actions.cancel')}</Link>
          </Button>
        </div>
      </form>
    </section>
  )
}
