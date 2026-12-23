export const colorPattern = /^#[0-9a-fA-F]{6}$/
export const languages = ['ar', 'en'] as const
export const themes = ['system', 'light', 'dark'] as const

export type Language = (typeof languages)[number]
export type Theme = (typeof themes)[number]
export type ResolvedTheme = Exclude<Theme, 'system'>
export interface Preferences {
  language: Language
  theme: Theme
  primary: string
}

export const defaults: Readonly<Preferences> = {
  language: 'ar',
  theme: 'system',
  primary: '#1E3A5F',
}

export const presets = {
  navy: '#1E3A5F',
  blue: '#2563EB',
  teal: '#0F766E',
  violet: '#6D28D9',
  slate: '#475569',
} as const

export const systemTheme = '(prefers-color-scheme: dark)'
const prefix = 'loyaltysaas.preferences.v1'

export function preferenceKey(accountId?: string) {
  return accountId ? `${prefix}.account.${encodeURIComponent(accountId)}` : `${prefix}.device`
}

export function readPreferences(accountId?: string): Preferences {
  try {
    const raw = localStorage.getItem(preferenceKey(accountId))
    const saved: unknown = raw ? JSON.parse(raw) : null
    if (saved && typeof saved === 'object') {
      const theme = 'theme' in saved ? themes.find((option) => option === saved.theme) : undefined
      const language =
        'language' in saved ? languages.find((option) => option === saved.language) : undefined
      const primary =
        'primary' in saved && typeof saved.primary === 'string' && colorPattern.test(saved.primary)
          ? saved.primary.toUpperCase()
          : defaults.primary
      return { theme: theme ?? defaults.theme, language: language ?? defaults.language, primary }
    }
  } catch {
    // The interface remains usable when the browser denies storage.
  }
  return { ...defaults }
}

export function writePreferences(value: Preferences, accountId?: string) {
  try {
    localStorage.setItem(preferenceKey(accountId), JSON.stringify(value))
  } catch {
    // Allow session-only preferences when storage is disabled.
  }
}

function luminance(color: string) {
  const rgb = [1, 3, 5].map((start) => {
    const channel = Number.parseInt(color.slice(start, start + 2), 16) / 255
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * (rgb[0] ?? 0) + 0.7152 * (rgb[1] ?? 0) + 0.0722 * (rgb[2] ?? 0)
}

export function primaryForeground(color: string) {
  const light = luminance(color)
  return 1.05 / (light + 0.05) >= (light + 0.05) / 0.05 ? '#FFFFFF' : '#000000'
}

export function applyPreferences(preferences: Preferences, effectiveTheme: ResolvedTheme) {
  const root = document.documentElement
  root.lang = preferences.language
  root.dir = preferences.language === 'ar' ? 'rtl' : 'ltr'
  root.dataset.theme = effectiveTheme
  const foreground = primaryForeground(preferences.primary)
  root.style.setProperty('--primary', preferences.primary)
  root.style.setProperty('--primary-foreground', foreground)
  root.style.setProperty('--primary-hover-base', foreground === '#FFFFFF' ? '#000000' : '#FFFFFF')
}
