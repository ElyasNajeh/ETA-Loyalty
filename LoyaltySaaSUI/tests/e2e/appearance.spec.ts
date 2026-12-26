import AxeBuilder from '@axe-core/playwright'
import { expect } from '@playwright/test'
import { fixtureIdentity } from '../fixtures/auth'
import { mockDashboard, test } from '../fixtures/mocked-api'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: fixtureIdentity() }))
})

const variants = [360, 768, 1440].flatMap((width) =>
  (['light', 'dark'] as const).flatMap((colorScheme) => [
    { language: 'ar', title: 'المظهر', dir: 'rtl', colorScheme, width },
    { language: 'en', title: 'Appearance', dir: 'ltr', colorScheme, width },
  ]),
)

for (const variant of variants) {
  test(`${variant.language} ${variant.colorScheme} at ${variant.width}px is accessible and fits the viewport`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: variant.width, height: 900 })
    await page.emulateMedia({ colorScheme: variant.colorScheme, reducedMotion: 'reduce' })
    await page.goto('/admin/account/appearance')
    if (variant.language === 'en')
      await page.getByRole('banner').getByText('English', { exact: true }).click()
    await expect(page.getByRole('heading', { name: variant.title })).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('dir', variant.dir)
    await expect(page.locator('html')).toHaveAttribute('data-theme', variant.colorScheme)
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
    expect(overflow).toBe(false)
    const result = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
    expect(result.violations).toEqual([])
  })
}

test('language, colors and appearance persist, and reset has keyboard focus management', async ({
  page,
}) => {
  const policyViolations: string[] = []
  page.on('console', (message) => {
    if (/Content Security Policy/i.test(message.text())) policyViolations.push(message.text())
  })
  await page.setViewportSize({ width: 768, height: 1024 })
  await page.goto('/admin/account/appearance')
  await page.getByRole('banner').getByText('English', { exact: true }).click()
  await page.getByRole('main').getByText('Dark', { exact: true }).click()
  await page.getByText('Custom color', { exact: true }).click()
  await page.getByRole('slider', { name: 'Saturation', exact: true }).press('Home')
  await page.getByRole('slider', { name: 'Brightness', exact: true }).press('End')
  await expect(page.locator('.appearance-live-color')).toHaveCSS('color', 'rgb(0, 0, 0)')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.getByText('Custom color', { exact: true }).click()
  await expect(page.getByRole('slider', { name: 'Brightness', exact: true })).toHaveValue('100')
  await expect(page.getByText('#FFFFFF', { exact: true })).toHaveCount(0)
  const reset = page.getByRole('button', { name: 'Reset to default' })
  await reset.focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('alertdialog')
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(reset).toBeFocused()
  await reset.click()
  await dialog.getByRole('button', { name: 'Reset to default' }).click()
  await expect(page.locator('html')).toHaveAttribute('lang', 'ar')
  await page.getByText('لون مخصص', { exact: true }).click()
  await expect(page.getByRole('slider', { name: 'السطوع', exact: true })).toHaveValue('37')
  expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)).toBe(false)
  expect(policyViolations).toEqual([])
})

test('early preferences apply before the application module loads', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem(
      'loyaltysaas.preferences.v1.device',
      JSON.stringify({ language: 'en', theme: 'dark' }),
    )
  })
  await page.route('**/assets/*.js', (route) => route.abort())
  await page.goto('/admin/account/appearance')
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
})

test('unknown paths show the localized fallback with a route back', async ({ page }) => {
  await mockDashboard(page)
  await page.goto('/missing-path')
  await expect(page.getByRole('heading', { name: 'الصفحة غير موجودة' })).toBeVisible()
  await page.getByRole('link').click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(
    page.getByRole('main').getByText('Test fixture-admin', { exact: true }),
  ).toBeVisible()
})
