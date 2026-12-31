import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import * as z from 'zod/mini'
import { LoadingButton } from '@/components/shared/loading-button'
import { PhoneCountryField } from '@/components/shared/phone-country-field'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import {
  customerPhone,
  defaultPhoneCountry,
  normalizeCustomerPhone,
  phoneCountry,
  validCustomerPhone,
} from '@/lib/customer-phone'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { useOwnerApi, type Schema } from './api'

const schema = z
  .object({ phone: customerPhone, phoneCountry })
  .check(z.refine(validCustomerPhone, { path: ['phone'], error: 'monitor.phoneFormat' }))

export default function EditCustomerPhone({
  customer,
  close,
}: {
  customer: Pick<Schema['CustomerDetail'], 'id' | 'phone'>
  close: () => void
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const query = useQueryClient()
  const lock = useSubmissionLock()
  const [confirm, setConfirm] = useState(false)
  const [error, setError] = useState<ApiError>()
  const form = useValidatedForm(schema, {
    phone: customer.phone,
    phoneCountry: customer.phone.startsWith('+972') ? 'IL' : defaultPhoneCountry,
  })
  const { isDirty, isSubmitting, errors } = form.formState
  return (
    <form
      className="col-span-full grid min-w-0 gap-3 rounded-lg border border-border p-3"
      noValidate
      onSubmit={form.handleSubmit((values) =>
        lock(async () => {
          const number = normalizeCustomerPhone(values.phone, values.phoneCountry)
          if (!number || number === customer.phone) {
            close()
            return
          }
          setError(undefined)
          try {
            await api.request(`/my/customers/${customer.id}`, {
              method: 'PATCH',
              data: { phone: number },
            })
            await query.invalidateQueries({ queryKey: [...api.key, 'customers'] })
            close()
          } catch (failure) {
            const problem = normalizeApiError(failure)
            if (!mapFieldErrors(problem, ['phone'], form.setError)) setError(problem)
          }
        }),
      )}
    >
      <UnsavedChanges dirty={isDirty} pending={isSubmitting} watchSearch />
      <ConfirmDialog
        open={confirm}
        title={t('auth.discardTitle')}
        description={t('auth.discardDescription')}
        confirmLabel={t('auth.discard')}
        onCancel={() => setConfirm(false)}
        onConfirm={close}
      />
      <PhoneCountryField field={form.register('phoneCountry')} />
      <TextField
        label={t('manage.phone')}
        field={form.register('phone')}
        required
        type="tel"
        dir="ltr"
        autoComplete="tel"
        description={t('monitor.phoneHelp')}
        error={errors.phone?.message}
      />
      <FormFailure error={error} />
      <div className="flex flex-wrap gap-2">
        <LoadingButton type="submit" pending={isSubmitting} disabled={!isDirty}>
          {t('actions.save')}
        </LoadingButton>
        <Button
          type="button"
          variant="outline"
          disabled={isSubmitting}
          onClick={() => (isDirty ? setConfirm(true) : close())}
        >
          {t('actions.cancel')}
        </Button>
      </div>
    </form>
  )
}
