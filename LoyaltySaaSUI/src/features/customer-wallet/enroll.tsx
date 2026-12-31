import { PhoneCountryField } from '@/components/shared/phone-country-field'
import {
  customerPhone,
  defaultPhoneCountry,
  normalizeCustomerPhone,
  phoneCountry,
  validCustomerPhone,
} from '@/lib/customer-phone'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Controller } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import * as z from 'zod/mini'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { FormFailure } from '@/features/auth/form-controls'
import { translatedField } from '@/features/merchants/data-format'
import { usePreferences } from '@/features/preferences/context'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { apiRequest } from '@/lib/api/client'
import { apiResourceUrl } from '@/lib/api/config'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { businessTimeZone } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { BirthdayField } from './birthday-field'
import { customerApi, Shell, WalletAccess } from './page'

type EnrollmentPage = components['schemas']['EnrollmentPage']

export function Component() {
  const { t } = useTranslation()
  const { code = '' } = useParams()
  const query = useQuery<EnrollmentPage, ApiError>({
    queryKey: ['wallet-enrollment', code],
    enabled: /^[a-f0-9]{32}$/.test(code),
    queryFn: ({ signal }) => apiRequest(`${customerApi}/enroll/${code}`, { signal }),
  })
  return (
    <Shell title={t('monitor.enroll')}>
      {/^[a-f0-9]{32}$/.test(code) ? (
        <QuerySection query={query}>
          {(info) => <EnrollmentForm info={info} code={code} />}
        </QuerySection>
      ) : (
        <p>{t('feedback.notFoundDescription')}</p>
      )}
    </Shell>
  )
}

function EnrollmentForm({ info, code }: { info: EnrollmentPage; code: string }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const [accepted, setAccepted] = useState(false)
  const [error, setError] = useState<ApiError>()
  const [pending, setPending] = useState(false)
  const [logoFailed, setLogoFailed] = useState(false)
  const lock = useSubmissionLock()
  const today = new Intl.DateTimeFormat('sv-SE', {
    timeZone: businessTimeZone,
    dateStyle: 'short',
  }).format(new Date())
  const form = useValidatedForm(
    z
      .object({
        full_name: z
          .string()
          .check(
            z.trim(),
            z.minLength(1, 'validation.required'),
            z.maxLength(200, 'validation.invalid'),
          ),
        phone: customerPhone,
        phoneCountry,
        date_of_birth: z.union(
          [
            z.literal(''),
            z.iso
              .date({ error: 'monitor.birthDateInvalid' })
              .check(
                z.refine(
                  (value) => value >= '0001-01-01' && value <= today,
                  'monitor.birthDateInvalid',
                ),
              ),
          ],
          'monitor.birthDateInvalid',
        ),
        promotional_consent: z.boolean(),
      })
      .check(z.refine(validCustomerPhone, { path: ['phone'], error: 'monitor.phoneFormat' })),
    {
      full_name: '',
      phone: '',
      phoneCountry: defaultPhoneCountry,
      date_of_birth: '',
      promotional_consent: false,
    },
  )
  return (
    <>
      <div className="flex min-w-0 items-center gap-3 border-b border-border pb-4">
        {info.has_merchant_logo && !logoFailed && (
          <img
            className="size-12 shrink-0 rounded-lg object-contain"
            src={apiResourceUrl(`${customerApi}/enroll/${code}/logo`)}
            alt=""
            onError={() => setLogoFailed(true)}
          />
        )}
        <div className="min-w-0">
          <h2 className="text-lg font-semibold wrap-anywhere">
            <bdi>
              {translatedField(
                info.merchant_name,
                info.merchant_name_ar,
                info.merchant_name_en,
                language,
              ) ?? info.merchant_name}
            </bdi>
          </h2>
          <p className="text-sm text-muted-foreground wrap-anywhere">
            <bdi>
              {translatedField(
                info.branch_name,
                info.branch_name_ar,
                info.branch_name_en,
                language,
              )}
            </bdi>
          </p>
        </div>
      </div>
      {accepted ? (
        <>
          <p>{t('monitor.enrollAccepted')}</p>
          <WalletAccess enrolled />
        </>
      ) : (
        <form
          className="grid min-w-0 grid-cols-1 gap-3"
          noValidate
          onSubmit={form.handleSubmit(({ phoneCountry: country, ...draft }) =>
            lock(async () => {
              setPending(true)
              setError(undefined)
              try {
                const data: components['schemas']['EnrollmentInput'] = {
                  ...draft,
                  phone: normalizeCustomerPhone(draft.phone, country) ?? draft.phone,
                  date_of_birth: draft.date_of_birth || undefined,
                  consent_language: language,
                  consent_version: info.consent_version,
                }
                await apiRequest(`${customerApi}/enroll/${code}`, { method: 'POST', data })
                form.reset()
                setAccepted(true)
              } catch (failure) {
                const issue = normalizeApiError(failure)
                if (!mapFieldErrors(issue, ['full_name', 'phone', 'date_of_birth'], form.setError))
                  setError(issue)
              } finally {
                setPending(false)
              }
            }),
          )}
        >
          <TextField
            label={t('monitor.fullName')}
            field={form.register('full_name')}
            error={form.formState.errors.full_name?.message}
            required
            autoComplete="name"
          />
          <PhoneCountryField field={form.register('phoneCountry')} />
          <TextField
            label={t('monitor.phone')}
            field={form.register('phone')}
            error={form.formState.errors.phone?.message}
            required
            type="tel"
            inputMode="tel"
            autoComplete="tel"
            description={t('monitor.phoneHelp')}
            dir="ltr"
          />
          <Controller
            name="date_of_birth"
            control={form.control}
            render={({ field, fieldState }) => (
              <BirthdayField field={field} error={fieldState.error?.message} />
            )}
          />
          <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg bg-muted/50 p-3 text-sm">
            <input
              className="mt-1 size-4 shrink-0 accent-primary"
              type="checkbox"
              {...form.register('promotional_consent')}
            />
            <span>
              {t('monitor.promotionalConsent')}
              <span className="mt-1 block text-xs text-muted-foreground">
                {t('monitor.optionalPromotions')}
              </span>
            </span>
          </label>
          <LoadingButton type="submit" pending={pending}>
            {t('monitor.enrollAction')}
          </LoadingButton>
          <FormFailure error={error} wait={0} />
        </form>
      )}
    </>
  )
}
