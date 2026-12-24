export const colorPattern = /^#[0-9a-fA-F]{6}$/
export const languages = ['ar', 'en'] as const
export const themes = ['system', 'light', 'dark'] as const

export type Language = (typeof languages)[number]
export type Theme = (typeof themes)[number]
export type ResolvedTheme = Exclude<Theme, 'system'>
export const paletteColors = ['accent', 'sidebar', 'background', 'surface', 'text'] as const
export type PaletteColor = (typeof paletteColors)[number]
export interface Preferences {
  language: Language
  theme: Theme
  primary: string
  palette?: Partial<Record<PaletteColor, string>>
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
      const palette: Preferences['palette'] = {}
      if ('palette' in saved && saved.palette && typeof saved.palette === 'object') {
        for (const key of paletteColors) {
          const value: unknown = Object.getOwnPropertyDescriptor(saved.palette, key)?.value
          if (typeof value === 'string' && colorPattern.test(value))
            palette[key] = value.toUpperCase()
        }
      }
      return {
        theme: theme ?? defaults.theme,
        language: language ?? defaults.language,
        primary,
        ...(Object.keys(palette).length && { palette }),
      }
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

export function contrast(first: string, second: string) {
  const a = luminance(first) + 0.05
  const b = luminance(second) + 0.05
  return Math.max(a, b) / Math.min(a, b)
}

export const themePalette = {
  light: {
    accent: '#2563EB',
    sidebar: '#FFFFFF',
    background: '#F8FAFC',
    surface: '#FFFFFF',
    text: '#15233B',
  },
  dark: {
    accent: '#8AB4FF',
    sidebar: '#1E293B',
    background: '#0F172A',
    surface: '#1E293B',
    text: '#F1F5F9',
  },
}

export function accessiblePalette(preferences: Preferences, mode: ResolvedTheme) {
  const base = themePalette[mode]
  const palette = { ...base }
  const options = preferences.palette
  const semantic =
    mode === 'light'
      ? ['#475569', '#B91C1C', '#126346', '#8C4D0E', '#1D4ED8']
      : ['#C2CCDA', '#FDA4A4', '#86EFAC', '#FDE68A', '#A6C7FF']
  for (const key of ['sidebar', 'background', 'surface'] as const) {
    const value = options?.[key]
    if (
      value &&
      colorPattern.test(value) &&
      [...semantic, base.text].every((color) => contrast(value, color) >= 4.5)
    )
      palette[key] = value
  }
  const surfaces = [
    palette.background,
    palette.surface,
    palette.sidebar,
    mode === 'light' ? '#F1F5F9' : '#26364B',
  ]
  if (
    options?.text &&
    colorPattern.test(options.text) &&
    surfaces.every((color) => contrast(color, options.text ?? base.text) >= 4.5)
  )
    palette.text = options.text
  if (
    options?.accent &&
    colorPattern.test(options.accent) &&
    surfaces.every((color) => contrast(color, options.accent ?? base.accent) >= 4.5)
  )
    palette.accent = options.accent
  return palette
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
  const palette = accessiblePalette(preferences, effectiveTheme)
  for (const key of paletteColors) {
    const variable =
      key === 'text' ? '--foreground' : key === 'sidebar' ? '--sidebar-surface' : `--${key}`
    if (preferences.palette?.[key]) root.style.setProperty(variable, palette[key])
    else root.style.removeProperty(variable)
  }
  const textLink =
    contrast(palette.accent, palette.surface) >= 4.5 &&
    contrast(palette.accent, palette.background) >= 4.5
      ? palette.accent
      : palette.text
  root.style.setProperty('--link', textLink)
}
