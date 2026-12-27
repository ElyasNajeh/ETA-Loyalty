import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'
import { fixtureIdentity, problem } from '../fixtures/auth'
import type { Identity, Role } from '../../src/features/auth/contracts'
import { mockDashboard, test } from '../fixtures/mocked-api'

async function simulateSession(page: Page, initial?: Identity) {
  let identity = initial
  await mockDashboard(page)
  await page.route('**/api/v1/auth/me', (route) =>
    route.fulfill(
      identity ? { json: identity } : { status: 401, json: problem('AUTHENTICATION_REQUIRED') },
    ),
  )
  await page.route('**/api/v1/auth/refresh', (route) =>
    route.fulfill({ status: 401, json: problem('AUTHENTICATION_REQUIRED') }),
  )
  await page.route('**/api/v1/auth/logout', (route) => {
    identity = undefined
    return route.fulfill({ status: 204 })
  })
  await page.route('**/api/v1/my/merchant', (route) =>
    route.fulfill({ json: { name: 'Fixture shop', logo: null } }),
  )
  await page.route('**/api/v1/my/merchant/branding', (route) =>
    route.fulfill({
      json: { merchant: { name: 'Fixture shop' }, branch: { name: 'Main branch' } },
    }),
  )
  await page.route('**/api/v1/my/merchant/branding/logo', (route) => route.fulfill({ status: 404 }))
  return (next: Identity) => {
    identity = next
  }
}

async function enterEnglishCredentials(page: Page, username = 'test-admin') {
  await page.getByLabel('Username').fill(username)
  await page.locator('input[name="password"]').fill(' raw fixture password ')
}

const portals = [
  ['SUPER_ADMIN', '/admin'],
  ['MERCHANT_OWNER', '/merchant'],
  ['EMPLOYEE', '/employee'],
] as const satisfies ReadonlyArray<readonly [Role, string]>

for (const [role, portal] of portals) {
  test(`one login safely routes ${role}`, async ({ page }) => {
    const signIn = await simulateSession(page)
    await page.route('**/api/v1/auth/login', (route) => {
      expect(route.request().postDataJSON()).toEqual({
        username: 'test-admin',
        password: ' raw fixture password ',
      })
      const identity = fixtureIdentity(role)
      signIn(identity)
      return route.fulfill({ json: identity })
    })
    await page.goto(`${portal}/account`)
    await expect(page).toHaveURL(/\/login$/)
    await page.getByRole('button', { name: 'English' }).click()
    await enterEnglishCredentials(page)
    await page.locator('input[name="password"]').press('Enter')
    await expect(page).toHaveURL(
      role === 'SUPER_ADMIN'
        ? /\/admin\/account$/
        : new RegExp(`${portal}/settings\\?tab=account$`),
    )
    await expect(
      page.getByRole('main').getByText('Test fixture-admin', { exact: true }),
    ).toBeVisible()
    await page.goto('/login?returnTo=https://external.test')
    await expect(page).toHaveURL(new RegExp(`${portal}$`))
    await page.getByText('English', { exact: true }).click()
    await page.goto(role === 'EMPLOYEE' ? '/admin' : '/employee')
    await expect(page.getByRole('heading', { name: 'Access denied' })).toBeVisible()
    await page.getByRole('link', { name: 'Back to your workspace' }).click()
    await expect(page).toHaveURL(new RegExp(`${portal}$`))
    await page.goBack()
    await expect(page.getByRole('heading', { name: 'Access denied' })).toBeVisible()
    await page.goForward()
    await expect(page).toHaveURL(new RegExp(`${portal}$`))
  })
}

for (const role of ['MERCHANT_OWNER', 'EMPLOYEE'] as const) {
  test(`direct Super Admin URLs stay restricted for ${role}`, async ({ page }) => {
    const identity = fixtureIdentity(role)
    await simulateSession(page, identity)
    await page.addInitScript((id) => {
      localStorage.setItem(
        `loyaltysaas.preferences.v1.account.${id}`,
        JSON.stringify({ language: 'en' }),
      )
    }, identity.id)
    for (const path of [
      '/admin',
      '/admin/merchants',
      '/admin/subscriptions',
      '/admin/payments',
      '/admin/wallet',
      '/admin/marketing',
      '/admin/account/appearance',
    ]) {
      await page.goto(path)
      await expect(page.getByRole('heading', { name: 'Access denied' })).toBeVisible()
      await expect(page.getByRole('navigation', { name: 'Workspace navigation' })).toHaveCount(0)
    }
  })
}

test('validation, rate limiting, service failure and network errors have localized feedback', async ({
  page,
}) => {
  await simulateSession(page)
  let submissions = 0
  await page.route('**/api/v1/auth/login', (route) => {
    const outcome = [
      {
        status: 422,
        json: problem('VALIDATION_ERROR', [{ field: 'username', code: 'string_too_long' }]),
      },
      { status: 401, json: problem('INVALID_CREDENTIALS') },
      { status: 429, json: problem('RATE_LIMIT_EXCEEDED'), headers: { 'Retry-After': '2' } },
      { status: 503, json: problem('SERVICE_UNAVAILABLE') },
    ][submissions++]
    return outcome ? route.fulfill(outcome) : route.abort('failed')
  })
  await page.goto('/login')
  await page.getByText('English', { exact: true }).click()
  const login = page.getByRole('button', { name: 'Sign in' })
  const username = page.getByLabel('Username')
  const secret = page.locator('input[name="password"]')
  await login.click()
  await expect(username).toBeFocused()
  await expect(username).toHaveAttribute('aria-invalid', 'true')
  expect(submissions).toBe(0)
  await enterEnglishCredentials(page)
  await login.click()
  await expect(username).toHaveAttribute('aria-invalid', 'true')
  await expect(username).toBeFocused()
  await username.fill('corrected-name')
  await login.click()
  await expect(page.getByRole('alert')).toContainText('The username or password is incorrect.')
  await login.click()
  await expect(login).toBeDisabled()
  await expect(page.getByRole('alert')).toContainText('Try again in')
  await expect(login).toBeEnabled()
  await login.click()
  await expect(page.getByRole('alert')).toContainText('The service is temporarily unavailable.')
  await login.click()
  await expect(page.getByRole('alert')).toContainText('Unable to connect.')
  await expect(secret).toHaveValue(' raw fixture password ')
  await expect(page.getByText('Synthetic server detail')).toHaveCount(0)
})

test('verification masks content, shows delayed loading and recovers from an outage', async ({
  page,
}) => {
  await simulateSession(page, fixtureIdentity())
  let finish = () => {}
  const pending = new Promise<void>((resolve) => {
    finish = resolve
  })
  let verifications = 0
  await page.route('**/api/v1/auth/me', async (route) => {
    if (verifications++) return route.fulfill({ json: fixtureIdentity() })
    await pending
    return route.fulfill({ status: 503, json: problem('SERVICE_UNAVAILABLE') })
  })
  await page.goto('/admin')
  await expect(page.getByRole('heading')).toHaveCount(0)
  await expect(page.getByRole('status')).toBeVisible()
  finish()
  await page.getByText('English', { exact: true }).click()
  await expect(page.getByRole('heading', { name: 'We couldn’t verify your session' })).toBeVisible()
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(
    page.getByRole('main').getByText('Test fixture-admin', { exact: true }),
  ).toBeVisible()
})

test('a pending sign-in is submitted only once and clears when the request resolves', async ({
  page,
}) => {
  const signIn = await simulateSession(page)
  let finish = () => {}
  const pending = new Promise<void>((resolve) => {
    finish = resolve
  })
  let submissions = 0
  await page.route('**/api/v1/auth/login', async (route) => {
    submissions++
    await pending
    const identity = fixtureIdentity()
    signIn(identity)
    return route.fulfill({ json: identity })
  })
  await page.goto('/login')
  await page.getByRole('button', { name: 'English' }).click()
  await enterEnglishCredentials(page)
  const login = page.getByRole('button', { name: 'Sign in' })
  await page.locator('input[name="password"]').press('Enter')
  await page.locator('input[name="password"]').press('Enter')
  await expect(login).toBeDisabled()
  finish()
  await expect(page).toHaveURL(/\/admin$/)
  expect(submissions).toBe(1)
})

test('account-scoped settings survive logout and remain isolated when switching accounts', async ({
  page,
}) => {
  const signIn = await simulateSession(page)
  await page.route('**/api/v1/auth/login', (route) => {
    const { username } = route.request().postDataJSON() as { username: string }
    const identity = fixtureIdentity('SUPER_ADMIN', username)
    signIn(identity)
    return route.fulfill({ json: identity })
  })
  await page.goto('/login')
  await page.getByRole('button', { name: 'English' }).click()
  await enterEnglishCredentials(page, 'first')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('main').getByText('Test first', { exact: true })).toBeVisible()
  await page.getByText('English', { exact: true }).click()
  await page.emulateMedia({ colorScheme: 'light' })
  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.getByRole('main').getByRole('link', { name: 'Account settings' }).click()
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await enterEnglishCredentials(page, 'second')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('main').getByText('Test second', { exact: true })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('lang', 'ar')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.emulateMedia({ colorScheme: 'dark' })
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await expect(page.getByRole('main').getByText('Test first', { exact: true })).toHaveCount(0)
})

test('compact controls are keyboard operable and preserve an explicit theme across reload', async ({
  page,
}) => {
  await simulateSession(page)
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.goto('/login')
  const header = page.getByRole('banner')
  const root = page.locator('html')
  const english = header.getByRole('button', { name: 'English', exact: true })
  await english.focus()
  await page.keyboard.press('Enter')
  const arabic = header.getByRole('button', { name: 'العربية', exact: true })
  await expect(root).toHaveAttribute('dir', 'ltr')
  await expect(arabic).toBeFocused()
  await expect(english).toHaveCount(0)
  await page.keyboard.press('Tab')
  await expect(header.getByRole('button', { name: 'Switch to light theme' })).toBeFocused()
  await page.keyboard.press('Space')
  await expect(root).toHaveAttribute('data-theme', 'light')
  await page.reload()
  await expect(root).toHaveAttribute('data-theme', 'light')
  await arabic.click()
  await expect(root).toHaveAttribute('dir', 'rtl')
  await expect(english).toBeVisible()
})

for (const [width, scheme, language] of [
  [320, 'dark', 'ar'],
  [360, 'light', 'ar'],
  [768, 'dark', 'en'],
  [1024, 'light', 'ar'],
  [1440, 'dark', 'ar'],
  [1440, 'light', 'en'],
  [1920, 'dark', 'en'],
] as const) {
  test(`login accessibility at ${width}px, ${scheme}, ${language}`, async ({ page }) => {
    await simulateSession(page)
    await page.setViewportSize({ width, height: 900 })
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' })
    await page.goto('/login')
    if (language === 'en') await page.getByText('English', { exact: true }).click()
    await expect(
      page.getByRole('heading', { name: language === 'en' ? 'Sign in' : 'تسجيل الدخول' }),
    ).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('dir', language === 'en' ? 'ltr' : 'rtl')
    await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
    await expect(page.getByRole('complementary').getByRole('img', { name: 'ETA' })).toBeVisible()
    const result = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
    expect(result.violations).toEqual([])
    await page
      .getByRole('button', { name: language === 'en' ? 'Show password' : 'إظهار كلمة المرور' })
      .click()
    await expect(page.locator('input[autocomplete="current-password"]')).toHaveAttribute(
      'type',
      'text',
    )
  })
}
