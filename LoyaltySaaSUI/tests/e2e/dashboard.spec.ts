import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import { fixtureIdentity } from '../fixtures/auth'
import { dashboard, dashboardPayment } from '../fixtures/dashboard'

for (const { language, width, heading } of [
  { language: 'en', width: 1440, heading: 'Dashboard' },
  { language: 'ar', width: 360, heading: 'لوحة المعلومات' },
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
    for (const [path, fixture] of Object.entries(dashboard)) {
      await page.route(
        (url) => url.pathname === `/api/v1${path}`,
        (route) => route.fulfill({ json: fixture }),
      )
    }
    await page.goto('/admin?preset=LAST_90_DAYS')
    await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('dir', language === 'ar' ? 'rtl' : 'ltr')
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
