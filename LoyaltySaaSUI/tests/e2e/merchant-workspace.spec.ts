import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'
import { fixtureIdentity, problem } from '../fixtures/auth'
import {
  east,
  fixturePage,
  ownerBranches,
  ownerDashboard,
  ownerEntitlement,
  west,
} from '../fixtures/merchant-workspace'
import { test } from '../fixtures/mocked-api'

async function workspace(
  page: Page,
  language: 'ar' | 'en' = 'en',
  theme: 'light' | 'dark' = 'light',
) {
  const identity = fixtureIdentity('MERCHANT_OWNER')
  await page.addInitScript(
    ({ id, language, theme }) => {
      localStorage.setItem(
        `loyaltysaas.preferences.v1.account.${id}`,
        JSON.stringify({ language, theme }),
      )
    },
    { id: identity.id, language, theme },
  )
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: identity }))
  await page.route('**/api/v1/my/merchant', (route) =>
    route.fulfill({ json: { name: 'Fixture Shop', logo: null } }),
  )
  await page.route(
    (url) => url.pathname === '/api/v1/my/subscription/branches',
    async (route) => {
      const id = new URL(route.request().url()).searchParams.get('branch_id')
      const items = id ? ownerBranches.filter((branch) => branch.branch_id === id) : ownerBranches
      await route.fulfill({ json: fixturePage(items) })
    },
  )
  await page.route(
    (url) => url.pathname === '/api/v1/my/subscription',
    (route) => route.fulfill({ json: ownerEntitlement }),
  )
  await page.route(
    (url) => url.pathname === '/api/v1/analytics/merchant/dashboard',
    async (route) => {
      const url = new URL(route.request().url())
      const id = url.searchParams.get('branch_id')
      const scope = ownerBranches.filter((branch) => id === null || branch.branch_id === id)
      await route.fulfill(
        scope.length
          ? {
              json: {
                ...ownerDashboard,
                total_customers: id === east ? 34 : id === west ? 12 : 46,
                alerts: scope,
              },
            }
          : { status: 404, json: problem('NOT_FOUND') },
      )
    },
  )
}

test('branch selection scopes reports and persists into branch navigation', async ({ page }) => {
  await workspace(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/merchant')
  await expect(page.getByText('46', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Earn points' })).toBeDisabled()
  await page.locator('summary[aria-label^="Branch selector"]').click()
  await page.getByRole('button', { name: /East branch/ }).click()
  await expect(page).toHaveURL(new RegExp(`branch=${east}`))
  await expect(page.getByText('34', { exact: true })).toBeVisible()
  await expect(page.getByText('46', { exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Earn points' })).toBeEnabled()
  const request = page.waitForRequest((item) => item.url().includes('preset=THIS_YEAR'))
  await page.getByLabel('Reporting period').selectOption('THIS_YEAR')
  expect(new URL((await request).url()).searchParams.get('branch_id')).toBe(east)
  const nav = page.getByRole('navigation', { name: 'Workspace navigation' })
  await expect(nav.getByRole('link', { name: 'Analytics', exact: true })).toHaveCount(0)
  await nav.getByRole('link', { name: 'Branches', exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`/merchant/branches\\?branch=${east}`))
  await expect(page.getByText('East Road')).toBeVisible()
  await expect(page.getByText('West Road')).toHaveCount(0)
  await page.goto(`/merchant?branch=${west}`)
  await expect(page.getByText('12', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Register customer' })).toBeDisabled()
  await expect(page.getByText(/needs current coverage/)).toBeVisible()
})

for (const [width, language, theme] of [
  [320, 'ar', 'dark'],
  [375, 'en', 'light'],
  [390, 'ar', 'light'],
  [768, 'en', 'dark'],
  [1024, 'ar', 'dark'],
  [1440, 'en', 'light'],
  [1920, 'ar', 'light'],
] as const) {
  test(`owner dashboard at ${width}px in ${language} ${theme}`, async ({ page }) => {
    await workspace(page, language, theme)
    await page.setViewportSize({ width, height: 880 })
    await page.goto('/merchant')
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('dir', language === 'ar' ? 'rtl' : 'ltr')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width)
    const branch = page.locator('summary').first()
    await branch.focus()
    await branch.press('Enter')
    await expect(page.getByRole('searchbox')).toBeVisible()
    await branch.press('Escape')
    await expect(page.getByRole('searchbox')).toHaveCount(0)
    if (width === 320 || width === 1440) {
      const result = await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
        .analyze()
      expect(result.violations).toEqual([])
    }
  })
}
