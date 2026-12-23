import { useQueryClient } from '@tanstack/react-query'
import { Check, CheckCircle2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Controller, type FieldPath } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { ImageUpload } from '@/components/shared/image-upload'
import { LoadingButton } from '@/components/shared/loading-button'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { useRetrySeconds } from '@/features/auth/use-retry-seconds'
import { normalizeApiError, ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import type { components } from '@/lib/api/generated'
import { merchantPath, merchantsPath, useMerchantsApi } from './api'
import {
  BranchInputs,
  MerchantInputs,
  NewPasswordField,
  OwnerInputs,
  WorkingHoursEditor,
} from './form-fields'
import {
  branchPayload,
  merchantSlug,
  merchantPayload,
  wizardDefaults,
  wizardSchema,
  type WizardValues,
} from './forms'
import { PageHeader } from './presentation'

const steps = ['merchant', 'owner', 'first_branch'] as const
const knownFields: FieldPath<WizardValues>[] = [
  'merchant.name_ar',
  'merchant.name_en',
  'merchant.slug',
  'merchant.business_type_ar',
  'merchant.business_type_en',
  'merchant.email',
  'merchant.phone',
  'merchant.description_ar',
  'merchant.description_en',
  'owner.full_name',
  'owner.username',
  'owner.email',
  'owner.password',
  'owner.confirmation',
  'first_branch.name_ar',
  'first_branch.name_en',
  'first_branch.address_ar',
  'first_branch.address_en',
  'first_branch.phone',
  'first_branch.latitude',
  'first_branch.longitude',
  'first_branch.working_hours',
]

export function Component() {
  const { t } = useTranslation()
  const api = useMerchantsApi()
  const cache = useQueryClient()
  const form = useValidatedForm(wizardSchema, wizardDefaults)
  const { errors, isSubmitting, isDirty } = form.formState
  const [step, setStep] = useState<(typeof steps)[number]>('merchant')
  const [review, setReview] = useState(false)
  const [completed, setCompleted] = useState(0)
  const [logo, setLogo] = useState<File | null>(null)
  const [created, setCreated] = useState<string>()
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<ApiError>()
  const [uncertain, setUncertain] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const focus = useRef<FieldPath<WizardValues> | undefined>(undefined)
  const interaction = useRef(false)
  const autoSlug = useRef(true)
  const lock = useSubmissionLock()
  const wait = useRetrySeconds(error?.info.retryAt)
  const current = steps.indexOf(step)

  useEffect(() => {
    if (!interaction.current) return
    if (focus.current) {
      form.setFocus(focus.current)
      focus.current = undefined
    } else heading.current?.focus()
  }, [form, step, review])

  function changeStep(next: (typeof steps)[number], invalid?: FieldPath<WizardValues>) {
    interaction.current = true
    setReview(false)
    if (next === step && !review && invalid) form.setFocus(invalid)
    else focus.current = invalid
    setStep(next)
  }

  async function next() {
    if (!(await validateStep())) return
    setCompleted((previous) => Math.max(previous, current + 1))
    interaction.current = true
    if (step === 'first_branch') setReview(true)
    else setStep(step === 'merchant' ? 'owner' : 'first_branch')
  }

  async function validateStep() {
    if (await form.trigger(step)) return true
    const invalid = knownFields.find(
      (field) => field.startsWith(`${step}.`) && form.getFieldState(field).invalid,
    )
    if (invalid) form.setFocus(invalid)
    return false
  }

  function setSlug(name: string) {
    form.setValue('merchant.slug', merchantSlug(name), {
      shouldDirty: true,
      shouldValidate: Boolean(errors.merchant?.slug),
    })
  }

  async function upload(id: string, file: File) {
    setUploading(true)
    setError(undefined)
    try {
      const updated = await api.uploadLogo(id, file)
      cache.setQueryData(api.detail(id), updated)
      void cache.invalidateQueries({ queryKey: api.lists })
      setLogo(null)
      toast.success(t('manage.logoSaved'))
    } catch (failure) {
      const issue = normalizeApiError(failure)
      if (issue.kind !== 'cancelled') setError(issue)
    } finally {
      setUploading(false)
    }
  }

  async function create(values: WizardValues) {
    if (!review || uncertain || created || wait) return
    await lock(async () => {
      setError(undefined)
      const { full_name, username, email, password } = values.owner
      try {
        const merchant = await api.request<components['schemas']['MerchantCreated']>('/merchants', {
          method: 'POST',
          data: {
            ...merchantPayload(values.merchant),
            owner: { full_name, username, email, password },
            first_branch: branchPayload(values.first_branch),
          },
        })
        cache.setQueryData(api.detail(merchant.id), merchant)
        cache.setQueryData(api.owner(merchant.id), merchant.owner)
        cache.setQueryData(api.branch(merchant.id, merchant.first_branch.id), merchant.first_branch)
        void cache.invalidateQueries({ queryKey: api.lists })
        setCreated(merchant.id)
        form.reset(wizardDefaults)
        toast.success(t('manage.merchantCreated'))
        if (logo) await upload(merchant.id, logo)
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind === 'cancelled') return
        const conflict =
          issue.info.code === 'MERCHANT_SLUG_IN_USE'
            ? 'merchant.slug'
            : issue.info.code === 'USERNAME_IN_USE'
              ? 'owner.username'
              : issue.info.code === 'EMAIL_IN_USE'
                ? 'owner.email'
                : undefined
        if (conflict) form.setError(conflict, { message: issue.messageKey })
        const normalized = issue.info.fields?.map(({ field, code }) => ({
          code,
          field: field.startsWith('first_branch.working_hours.')
            ? 'first_branch.working_hours'
            : field.startsWith('owner.') || field.startsWith('first_branch.')
              ? field
              : `merchant.${field}`,
        }))
        const mapped = mapFieldErrors(
          new ApiError(issue.kind, issue.messageKey, { ...issue.info, fields: normalized }),
          knownFields,
          form.setError,
        )
        const field =
          conflict ??
          knownFields.find((candidate) => normalized?.some((item) => item.field === candidate))
        if (field) {
          const invalidStep = steps.find((item) => field.startsWith(`${item}.`))
          if (invalidStep) changeStep(invalidStep, field)
        }
        if (!mapped && !conflict) setError(issue)
        if (issue.kind !== 'http' || (issue.info.status ?? 0) >= 500) setUncertain(true)
      }
    })
  }

  if (created)
    return (
      <>
        <PageHeader
          title={t('manage.merchantCreated')}
          back={{ to: merchantsPath, label: t('workspace.merchants') }}
        />
        <section className="account-card grid gap-4">
          <CheckCircle2 className="size-7 text-success" aria-hidden="true" />
          <p>{t('manage.creationComplete')}</p>
          {logo && (
            <>
              <p className="text-sm text-muted-foreground">
                {t(
                  error
                    ? 'manage.logoNotSaved'
                    : uploading
                      ? 'manage.logoSaving'
                      : 'manage.logoReady',
                )}
              </p>
              <FormFailure error={error} wait={wait} />
              {error && (
                <ImageUpload
                  value={logo}
                  disabled={uploading}
                  onChange={(file) => {
                    setLogo(file)
                    setError(undefined)
                  }}
                />
              )}
              <LoadingButton
                className="justify-self-start"
                pending={uploading}
                disabled={wait > 0}
                onClick={() => void lock(() => upload(created, logo))}
              >
                {t('manage.retryLogo')}
              </LoadingButton>
            </>
          )}
          <Button asChild className="justify-self-start">
            <Link to={merchantPath(created)}>{t('manage.viewDetails')}</Link>
          </Button>
        </section>
      </>
    )

  const values = form.getValues()
  return (
    <>
      <PageHeader
        title={t('manage.addMerchant')}
        description={t('manage.wizardDescription')}
        back={{ to: merchantsPath, label: t('workspace.merchants') }}
      />
      <UnsavedChanges dirty={isDirty || Boolean(logo)} pending={isSubmitting} />
      <section className="account-card grid gap-5">
        <ol className="grid grid-cols-3" aria-label={t('manage.progress')}>
          {steps.map((item, index) => {
            const active = item === step
            const done = index < completed && (!active || review)
            const indicator = (
              <>
                <span
                  className={`z-10 grid size-8 place-items-center rounded-full border-2 transition-colors motion-reduce:transition-none ${active ? 'border-focus bg-primary text-primary-foreground' : done ? 'border-primary bg-primary text-primary-foreground' : 'border-border-strong bg-surface text-muted-foreground'}`}
                >
                  {done ? (
                    <Check className="size-4" aria-hidden="true" />
                  ) : (
                    t('manage.number', { count: index + 1 })
                  )}
                </span>
                <span className="max-w-full wrap-anywhere">{t(`manage.steps.${item}`)}</span>
                {done && <span className="sr-only">{t('manage.completedStep')}</span>}
              </>
            )
            const layout =
              'relative z-10 grid min-h-11 min-w-0 justify-items-center gap-1 rounded-lg px-1 py-1 text-center text-xs font-semibold sm:text-sm'
            return (
              <li
                key={item}
                aria-current={active ? 'step' : undefined}
                className="relative min-w-0"
              >
                {index < steps.length - 1 && (
                  <span
                    aria-hidden="true"
                    className={`absolute inset-s-1/2 top-5 h-0.5 w-full transition-colors motion-reduce:transition-none ${index < completed ? 'bg-primary' : 'bg-border-strong'}`}
                  />
                )}
                {done && !active ? (
                  <button
                    type="button"
                    className={`${layout} w-full hover:text-primary`}
                    disabled={isSubmitting}
                    onClick={async () => {
                      if (index > current && !(await validateStep())) return
                      changeStep(item)
                    }}
                  >
                    {indicator}
                  </button>
                ) : (
                  <span
                    className={`${layout} ${active ? 'text-foreground' : 'text-muted-foreground'}`}
                  >
                    {indicator}
                  </span>
                )}
              </li>
            )
          })}
        </ol>
        <h2 ref={heading} tabIndex={-1} className="text-xl font-bold focus:outline-none">
          {t(review ? 'manage.review' : `manage.steps.${step}`)}
        </h2>
        <form
          noValidate
          className="grid gap-4"
          onSubmit={(event) => {
            if (review) {
              void form.handleSubmit(create, (invalid) => {
                const target = steps.find((key) => invalid[key])
                const field = knownFields.find((key) => form.getFieldState(key).invalid)
                if (target) changeStep(target, field)
              })(event)
            } else {
              event.preventDefault()
              void next()
            }
          }}
        >
          {step === 'merchant' && (
            <>
              <MerchantInputs
                read={(name) => form.getValues(`merchant.${name}`)}
                write={(name, value) => {
                  form.setValue(`merchant.${name}`, value, {
                    shouldDirty: true,
                    shouldValidate: true,
                  })
                  if (name === 'name_en' && autoSlug.current) setSlug(value)
                }}
                regenerateSlug={() => {
                  autoSlug.current = true
                  setSlug(form.getValues('merchant.name_en'))
                }}
                bind={(name) => {
                  const field = form.register(`merchant.${name}`)
                  return {
                    field: {
                      ...field,
                      onChange(event) {
                        if (name === 'slug') autoSlug.current = false
                        if (name === 'name_en' && autoSlug.current)
                          setSlug(String(event.target.value))
                        return field.onChange(event)
                      },
                    },
                    error: errors.merchant?.[name]?.message,
                  }
                }}
              />
              <ImageUpload value={logo} onChange={setLogo} />
            </>
          )}
          {step === 'owner' && (
            <>
              <OwnerInputs
                bind={(name) => ({
                  field: form.register(`owner.${name}`),
                  error: errors.owner?.[name]?.message,
                })}
              />
              <p className="text-sm text-muted-foreground">{t('auth.passwordLength')}</p>
              <div className="grid gap-4 sm:grid-cols-2">
                <NewPasswordField
                  label={t('auth.password')}
                  field={form.register('owner.password')}
                  error={errors.owner?.password?.message}
                />
                <NewPasswordField
                  label={t('auth.field.password_confirmation')}
                  field={form.register('owner.confirmation')}
                  error={errors.owner?.confirmation?.message}
                />
              </div>
            </>
          )}
          {step === 'first_branch' && !review && (
            <>
              <BranchInputs
                read={(name) => form.getValues(`first_branch.${name}`)}
                write={(name, value) =>
                  form.setValue(`first_branch.${name}`, value, {
                    shouldDirty: true,
                    shouldValidate: true,
                  })
                }
                bind={(name) => ({
                  field: form.register(`first_branch.${name}`),
                  error: errors.first_branch?.[name]?.message,
                })}
              />
              <Controller
                control={form.control}
                name="first_branch.working_hours"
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
            </>
          )}
          {review && (
            <div className="grid gap-3 sm:grid-cols-3">
              {[
                [
                  'merchant',
                  values.merchant.name_ar,
                  values.merchant.name_en,
                  values.merchant.slug,
                  values.merchant.email,
                ],
                ['owner', values.owner.full_name, values.owner.username, values.owner.email],
                [
                  'first_branch',
                  values.first_branch.name_ar,
                  values.first_branch.name_en,
                  values.first_branch.address_ar,
                  values.first_branch.address_en,
                ],
              ].map(([item, ...details]) => (
                <section key={item} className="min-w-0 rounded-xl border border-border p-3">
                  <h3 className="font-semibold">{t(`manage.steps.${item}`)}</h3>
                  {Array.from(new Set(details.filter(Boolean))).map((detail) => (
                    <p className="mt-1 wrap-anywhere text-sm text-muted-foreground" key={detail}>
                      <bdi>{detail}</bdi>
                    </p>
                  ))}
                </section>
              ))}
            </div>
          )}
          <FormFailure error={error} wait={wait} />
          {uncertain && (
            <div className="rounded-lg border border-border p-3" role="status">
              <p>{t('manage.creationUncertain')}</p>
              <Button asChild variant="outline" className="mt-2">
                <Link
                  to={`${merchantsPath}?${new URLSearchParams({ search: values.merchant.slug.trim().toLowerCase() })}`}
                >
                  {t('manage.checkMerchants')}
                </Link>
              </Button>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
            <LoadingButton type="submit" pending={isSubmitting} disabled={uncertain || wait > 0}>
              {t(
                review
                  ? 'manage.confirmCreation'
                  : step === 'first_branch'
                    ? 'manage.review'
                    : 'manage.continue',
              )}
            </LoadingButton>
            {(review || current > 0) && (
              <Button
                variant="outline"
                disabled={isSubmitting}
                onClick={() => changeStep(review ? step : step === 'owner' ? 'merchant' : 'owner')}
              >
                {t('manage.back')}
              </Button>
            )}
            <Button asChild variant="ghost" aria-disabled={isSubmitting}>
              <Link to={merchantsPath}>{t('actions.cancel')}</Link>
            </Button>
          </div>
        </form>
      </section>
    </>
  )
}
