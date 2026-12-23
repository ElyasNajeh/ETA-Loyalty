import { createInstance } from 'i18next'
import { initReactI18next } from 'react-i18next'
import { readPreferences, type Language } from '@/features/preferences/preferences'
import ar from './ar/common.json'
import en from './en/common.json'
import arAuth from './ar/auth.json'
import enAuth from './en/auth.json'

export function createI18n(language: Language = 'ar') {
  const i18n = createInstance()
  void i18n.use(initReactI18next).init({
    resources: {
      ar: { translation: { ...ar, auth: arAuth } },
      en: { translation: { ...en, auth: enAuth } },
    },
    lng: language,
    supportedLngs: ['ar', 'en'],
    fallbackLng: 'ar',
    initAsync: false,
    interpolation: { escapeValue: false },
  })
  return i18n
}

export const i18n = createI18n(readPreferences().language)
