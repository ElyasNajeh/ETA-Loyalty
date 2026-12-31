import { useId } from 'react'
import type { UseFormRegisterReturn } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { FormField } from './form-field'

export function PhoneCountryField({ field }: { field: UseFormRegisterReturn }) {
  const id = useId()
  const { t } = useTranslation()
  return (
    <FormField id={id} label={t('monitor.phoneCountry')}>
      <select {...field} id={id} className="auth-input" dir="ltr">
        <option value="PS">+970 · {t('monitor.phoneCountryPS')}</option>
        <option value="IL">+972 · {t('monitor.phoneCountryIL')}</option>
      </select>
    </FormField>
  )
}
