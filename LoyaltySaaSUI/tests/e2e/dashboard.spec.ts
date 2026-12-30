import AxeBuilder from '@axe-core/playwright'
import { expect } from '@playwright/test'
import { fixtureIdentity, problem } from '../fixtures/auth'
import { dashboard, dashboardPayment } from '../fixtures/dashboard'
import { mockDashboard, test } from '../fixtures/mocked-api'

for (const { language, width, heading } of [
  { language: 'en', width: 1440, heading: 'Dashboard' },
  { language: 'ar', width: 320, heading: 'لوحة المعلومات' },
]) {
  test(`dashboard renders real contract values and accessible charts at ${width}px (${language})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 1000 })
    const identity = fixtureIdentity()
    await page.addInitScript(
      ({ id, language }) => {
        localStorage.setItem(
          `loyaltysaas.preferences.v1.account.${id}`,
          JSON.stringify({
            language,
            theme: language === 'ar' ? 'dark' : 'light',
            primary: '#1E3A5F',
          }),
        )
      },
      { id: identity.id, language },
    )
    await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: identity }))
    await mockDashboard(page)
    await page.goto('/admin?preset=LAST_90_DAYS')
    await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('dir', language === 'ar' ? 'rtl' : 'ltr')
    await expect(page.locator('select').first()).toHaveValue('LAST_90_DAYS')
    const revenue = page.getByRole('link', {
      name: language === 'ar' ? 'الإيرادات والمدفوعات' : 'Revenue and payments',
    })
    await revenue.focus()
    await revenue.press('Enter')
    await expect(revenue).toHaveAttribute('aria-current', 'page')
    await page.reload()
    await expect(revenue).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('select').first()).toHaveValue('LAST_90_DAYS')
    const payment = page.locator(`a[href="/admin/payments?batch_id=${dashboardPayment}"]`)
    await expect(payment).toBeVisible()
    const chart = page
      .getByRole('heading', {
        name:
          language === 'ar'
            ? 'الإيرادات المحصّلة عبر الزمن بالدولار'
            : 'Collected revenue over time (USD)',
      })
      .locator('..')
    await expect(chart.locator('svg.recharts-surface')).toBeVisible()
    await chart.locator('summary').click()
    await expect(chart.getByRole('table')).toBeVisible()
    await expect(chart.getByRole('row')).toHaveCount(3)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    )
    const { violations } = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
      .analyze()
    expect(violations).toEqual([])
  })
}

test('the Arabic dashboard fits at 320px during loading, a report error, and recovery', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 950 })
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' })
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: fixtureIdentity() }))
  await mockDashboard(page)
  const path = '/analytics/admin/dashboard/finance'
  let release = () => {}
  const pending = new Promise<void>((resolve) => {
    release = resolve
  })
  let attempts = 0
  await page.route(
    (url) => url.pathname === `/api/v1${path}`,
    async (route) => {
      if (attempts++ > 0) return route.fulfill({ json: dashboard[path] })
      await pending
      return route.fulfill({
        status: 503,
        json: problem('SERVICE_UNAVAILABLE'),
        headers: { 'Retry-After': '1' },
      })
    },
  )
  await page.goto('/admin?tab=revenue')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  const finance = page.getByRole('region', { name: 'مالية الاشتراكات' })
  const documentWidth = () => page.evaluate(() => document.documentElement.scrollWidth)
  try {
    await expect(finance.getByRole('status')).toBeVisible()
    expect(await documentWidth()).toBeLessThanOrEqual(320)
  } finally {
    release()
  }
  const retry = finance.getByRole('button', { name: 'حاول مرة أخرى' })
  await expect(retry).toBeVisible()
  expect(await documentWidth()).toBeLessThanOrEqual(320)
  await retry.click()
  await expect(
    finance.locator(`a[href="/admin/payments?batch_id=${dashboardPayment}"]`),
  ).toBeVisible()
  expect(await documentWidth()).toBeLessThanOrEqual(320)
})
