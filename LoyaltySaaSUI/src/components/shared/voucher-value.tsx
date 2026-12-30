import { useTranslation } from 'react-i18next'
import type { Language } from '@/features/preferences/preferences'
import { businessText, formatCurrency, formatInteger } from '@/lib/format'

export function VoucherValue({
  value,
  language,
}: {
  value?: {
    amount: string
    currency: string
    branch_name?: string | null
    branch_name_ar?: string | null
    branch_name_en?: string | null
  } | null
  language: Language
}) {
  const { t } = useTranslation()
  if (!value) return null
  const branch = businessText(
    { ar: value.branch_name_ar, en: value.branch_name_en, legacy: value.branch_name },
    language,
  )?.text
  return (
    <span className="block text-sm wrap-anywhere">
      {t('monitor.voucherBalance')}{' '}
      <bdi>{formatCurrency(value.amount, value.currency, language)}</bdi>
      {branch && (
        <>
          {' '}
          · <bdi>{branch}</bdi>
        </>
      )}
    </span>
  )
}

export function VoucherConversion({
  points,
  value,
  currency,
  language,
}: {
  points: string | number
  value?: string | null
  currency?: string | null
  language: Language
}) {
  const { t } = useTranslation()
  if (!value || !currency) return null
  return (
    <span dir="auto">
      {t('monitor.voucherConversion', {
        points: formatInteger(points, language),
        value: formatCurrency(value, currency, language),
      })}
    </span>
  )
}
