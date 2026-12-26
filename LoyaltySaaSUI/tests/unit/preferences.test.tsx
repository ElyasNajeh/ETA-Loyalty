import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { AppProviders } from '@/app/providers'
import { AppearanceControls } from '@/components/shared/appearance-controls'
import { OwnerMerchantMark } from '@/components/shared/brand-mark'
import { Component as Appearance } from '@/features/preferences/appearance-page'
import { usePreferences } from '@/features/preferences/context'
import {
  accessiblePalette,
  contrast,
  defaults,
  preferenceKey,
  primaryForeground,
  readPreferences,
  themePalette,
  writePreferences,
} from '@/features/preferences/preferences'
import { createI18n } from '@/i18n'
import { setSystemDark } from './setup'

test('quick theme switching follows the effective system appearance and saves an explicit mode', async () => {
  const user = userEvent.setup()
  writePreferences({ ...defaults, language: 'en' })
  render(
    <AppProviders locale={createI18n('en')}>
      <AppearanceControls />
    </AppProviders>,
  )
  expect(screen.getByRole('button', { name: 'Switch to dark theme' })).toBeVisible()
  act(() => setSystemDark(true))
  const toggle = screen.getByRole('button', { name: 'Switch to light theme' })
  expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
  await user.click(toggle)
  expect(readPreferences().theme).toBe('light')
  expect(document.documentElement).toHaveAttribute('data-theme', 'light')
  await user.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
  act(() => setSystemDark(false))
  expect(readPreferences().theme).toBe('dark')
  expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
})

test('boots in Arabic and updates locale, direction, and the system theme in place', async () => {
  const locale = createI18n()
  const user = userEvent.setup()
  render(
    <AppProviders locale={locale}>
      <Appearance />
    </AppProviders>,
  )
  expect(await screen.findByRole('heading', { name: 'اللغة' })).toBeVisible()
  expect(document.documentElement).toHaveAttribute('lang', 'ar')
  expect(document.documentElement).toHaveAttribute('dir', 'rtl')
  act(() => setSystemDark(true))
  expect(document.documentElement).toHaveAttribute('data-theme', 'dark')

  await user.click(screen.getByText('English', { exact: true }))
  expect(await screen.findByRole('heading', { name: 'Language' })).toBeVisible()
  expect(document.documentElement).toHaveAttribute('dir', 'ltr')
  await user.click(screen.getByText('Light', { exact: true }))
  expect(document.documentElement).toHaveAttribute('data-theme', 'light')
  expect(readPreferences()).toMatchObject({ language: 'en', theme: 'light' })

  expect(readPreferences().primary).toBe(defaults.primary)
  await user.click(screen.getByText('Custom color', { exact: true }))
  const color = within(screen.getByRole('group', { name: 'Custom color' }))
  fireEvent.change(color.getByRole('slider', { name: 'Hue' }), { target: { value: '90' } })
  expect(readPreferences().primary).not.toBe(defaults.primary)
  fireEvent.change(color.getByRole('slider', { name: 'Saturation' }), { target: { value: '0' } })
  fireEvent.change(color.getByRole('slider', { name: 'Brightness' }), { target: { value: '100' } })
  expect(readPreferences().primary).toBe('#FFFFFF')
  expect(document.documentElement.style.getPropertyValue('--primary-foreground')).toBe('#000000')
  expect(screen.queryByText('#FFFFFF')).toBeNull()
})

function PreferenceProbe() {
  const { preferences } = usePreferences()
  return <output>{`${preferences.language}/${preferences.primary}`}</output>
}

test('the merchant mark uses the authorized logo endpoint and the selected business name', () => {
  const locale = createI18n()
  render(
    <AppProviders locale={locale}>
      <OwnerMerchantMark
        merchant={{ name: 'Shop', name_ar: 'المتجر', name_en: 'Shop', logo: 'managed-image' }}
      />
    </AppProviders>,
  )
  const mark = screen.getByRole('img', { name: 'المتجر' })
  expect(mark).toHaveAttribute('src', '/api/v1/my/merchant/logo')
  fireEvent.error(mark)
  expect(screen.queryByRole('img')).toBeNull()
})

test('account switches load independent preferences and invalid device settings use defaults', () => {
  localStorage.setItem(
    preferenceKey(),
    JSON.stringify({ language: 'de', theme: 'bad', primary: 'red' }),
  )
  expect(readPreferences()).toEqual(defaults)
  writePreferences({ ...defaults, language: 'en', primary: '#2563EB' }, 'first')
  writePreferences({ ...defaults, primary: '#0F766E' }, 'second')
  const locale = createI18n()
  const { rerender } = render(
    <AppProviders scope={{ userId: 'first' }} locale={locale}>
      <PreferenceProbe />
    </AppProviders>,
  )
  expect(screen.getByRole('status')).toHaveTextContent('en/#2563EB')
  rerender(
    <AppProviders scope={{ userId: 'second' }} locale={locale}>
      <PreferenceProbe />
    </AppProviders>,
  )
  expect(screen.getByRole('status')).toHaveTextContent('ar/#0F766E')
  expect(readPreferences('first').primary).toBe('#2563EB')
  expect(readPreferences().primary).toBe('#1E3A5F')
  expect(primaryForeground('#737373')).toBe('#FFFFFF')
  expect(primaryForeground('#777777')).toBe('#000000')
})

test('custom colors fall back independently by theme and remain isolated between accounts', () => {
  const first = {
    ...defaults,
    language: 'en' as const,
    palette: { background: '#FFFFFF', surface: '#F5F7FA', text: '#334155' },
  }
  writePreferences(first, 'first')
  localStorage.setItem(
    preferenceKey('second'),
    JSON.stringify({ palette: { accent: 'bad', sidebar: '#111827' } }),
  )
  const one = readPreferences('first')
  const two = readPreferences('second')
  expect(one).toEqual(first)
  expect(two.palette).toEqual({ sidebar: '#111827' })
  const light = accessiblePalette(one, 'light')
  expect(light.background).toBe('#FFFFFF')
  expect(contrast(light.text, light.surface)).toBeGreaterThanOrEqual(4.5)
  const dark = accessiblePalette(one, 'dark')
  expect(dark.background).toBe(themePalette.dark.background)
  expect(dark.text).toBe(themePalette.dark.text)
  expect(accessiblePalette(two, 'dark').sidebar).toBe('#111827')
})
