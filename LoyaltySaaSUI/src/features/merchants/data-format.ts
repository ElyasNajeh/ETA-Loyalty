import { businessText } from '@/lib/format'
import type { Language } from '@/features/preferences/preferences'
import type { Merchant } from './api'

export function translatedField(
  legacy: string | null | undefined,
  ar: string | null,
  en: string | null,
  language: Language,
) {
  return businessText({ legacy, ar, en }, language)?.text
}

export function merchantName(merchant: Merchant, language: Language) {
  return (
    translatedField(merchant.name, merchant.name_ar, merchant.name_en, language) ?? merchant.slug
  )
}
