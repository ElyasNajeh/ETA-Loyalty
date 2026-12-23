import { DirectionProvider } from '@radix-ui/react-direction'
import { useLayoutEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { PreferencesContext } from './context'
import {
  applyPreferences,
  defaults,
  colorPattern,
  readPreferences,
  systemTheme,
  writePreferences,
  type Preferences,
} from './preferences'

function observeSystemTheme(onChange: () => void) {
  const media = window.matchMedia(systemTheme)
  media.addEventListener('change', onChange)
  return () => media.removeEventListener('change', onChange)
}

function getSystemTheme() {
  return window.matchMedia(systemTheme).matches ? 'dark' : 'light'
}

export function PreferencesProvider({
  children,
  accountId,
}: {
  children: ReactNode
  accountId?: string
}) {
  return (
    <ScopedPreferences key={accountId ?? ''} accountId={accountId}>
      {children}
    </ScopedPreferences>
  )
}

function ScopedPreferences({ children, accountId }: { children: ReactNode; accountId?: string }) {
  const { i18n } = useTranslation()
  const [preferences, setPreferences] = useState(() => readPreferences(accountId))
  const systemAppearance = useSyncExternalStore(observeSystemTheme, getSystemTheme)
  const effectiveTheme = preferences.theme === 'system' ? systemAppearance : preferences.theme

  useLayoutEffect(() => {
    applyPreferences(preferences, effectiveTheme)
    writePreferences(preferences, accountId)
    if (i18n.resolvedLanguage !== preferences.language)
      void i18n.changeLanguage(preferences.language)
  }, [accountId, effectiveTheme, i18n, preferences])

  function update(values: Partial<Preferences>) {
    if (values.primary !== undefined && !colorPattern.test(values.primary)) return
    setPreferences((current) => ({ ...current, ...values }))
  }

  return (
    <PreferencesContext.Provider
      value={{ preferences, effectiveTheme, update, reset: () => setPreferences({ ...defaults }) }}
    >
      <DirectionProvider dir={preferences.language === 'ar' ? 'rtl' : 'ltr'}>
        {children}
      </DirectionProvider>
    </PreferencesContext.Provider>
  )
}
