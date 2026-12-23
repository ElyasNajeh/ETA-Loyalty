import { createContext, useContext } from 'react'
import type { Preferences, ResolvedTheme } from './preferences'

export const PreferencesContext = createContext<{
  preferences: Preferences
  effectiveTheme: ResolvedTheme
  update: (values: Partial<Preferences>) => void
  reset: () => void
} | null>(null)

export function usePreferences() {
  const context = useContext(PreferencesContext)
  if (!context) throw new Error('PreferencesProvider is required')
  return context
}
