import { Building2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { apiResourceUrl } from '@/lib/api/config'
import type { components } from '@/lib/api/generated'
import { businessText } from '@/lib/format'
import { usePreferences } from '@/features/preferences/context'

type MerchantBrand = Pick<
  components['schemas']['MerchantResponse'],
  'name' | 'name_ar' | 'name_en' | 'logo'
>

export function EmployeeMerchantMark() {
  const { t } = useTranslation()
  const [unavailable, setUnavailable] = useState(false)
  return unavailable ? (
    <Building2 className="size-7" aria-hidden="true" />
  ) : (
    <img
      src={apiResourceUrl('/my/merchant/branding/logo')}
      alt={t('auth.merchantLogo')}
      width="44"
      height="44"
      className="size-11 shrink-0 object-contain"
      onError={() => setUnavailable(true)}
    />
  )
}

export function OwnerMerchantMark({ merchant }: { merchant: MerchantBrand }) {
  const { preferences } = usePreferences()
  const [unavailable, setUnavailable] = useState<string | null>(null)
  const name = businessText(
    { ar: merchant.name_ar, en: merchant.name_en, legacy: merchant.name },
    preferences.language,
  )
  if (!merchant.logo || unavailable === merchant.logo) {
    return <Building2 className="size-7" aria-hidden="true" />
  }
  return (
    <img
      src={apiResourceUrl('/my/merchant/logo')}
      alt={name?.text ?? ''}
      width="44"
      height="44"
      className="size-11 shrink-0 object-contain"
      onError={() => setUnavailable(merchant.logo)}
    />
  )
}
