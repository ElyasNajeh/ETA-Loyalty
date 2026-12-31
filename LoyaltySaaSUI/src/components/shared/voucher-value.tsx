import { useTranslation } from 'react-i18next'
import type { Language } from '@/features/preferences/preferences'
import { businessText, formatCurrency, formatInteger } from '@/lib/format'

export function VoucherValue({
  value,
  language,
  showBranch = false,
}: {
  value?: {
    amount: string
    currency: string
    branch_name?: string | null
    branch_name_ar?: string | null
    branch_name_en?: string | null
  } | null
  language: Language
  showBranch?: boolean
}) {
  const { t } = useTranslation()
  if (!value) return null
  const branch =
    showBranch &&
    businessText(
      { ar: value.branch_name_ar, en: value.branch_name_en, legacy: value.branch_name },
      language,
    )?.text
  return (
    <span className="block text-sm wrap-anywhere">
      {t('monitor.voucherBalance')} ={' '}
      <bdi>{formatCurrency(value.amount, value.currency, language, 0)}</bdi>
      {branch && <bdi className="block text-xs text-muted-foreground">{branch}</bdi>}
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
