import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'
import {
  mockDashboard,
  mockEmployeeDashboard,
  mockOwnerDashboard,
  test,
} from '../fixtures/mocked-api'
import { fixtureIdentity, problem } from '../fixtures/auth'
import { dashboardPayment } from '../fixtures/dashboard'

const merchantId = '29903c88-88ed-4afd-a0d9-73c3e8ab0fa1'
const merchant = {
  id: merchantId,
  name: 'Cedar Market',
  name_ar: 'أسواق الأرز',
  name_en: 'Cedar Market',
  slug: 'cedar-market',
  business_type: 'Retail',
  business_type_ar: 'تجزئة',
  business_type_en: 'Retail',
  description: null,
  description_ar: null,
  description_en: null,
  email: 'shop@example.com',
  phone: null,
  is_active: true,
  logo: null,
  created_at: '2026-08-12T12:00:00Z',
  updated_at: '2026-08-12T12:00:00Z',
}

async function setIdentity(
  page: Page,
  role: Parameters<typeof fixtureIdentity>[0] = 'SUPER_ADMIN',
) {
  const identity = fixtureIdentity(role)
  await page.addInitScript((id) => {
    localStorage.setItem(
      `loyaltysaas.preferences.v1.account.${id}`,
      JSON.stringify({ language: 'en', theme: 'system', primary: '#0F766E' }),
    )
  }, identity.id)
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: identity }))
  await page.route('**/api/v1/translation-assistance', (route) =>
    route.fulfill({ json: { enabled: false } }),
  )
  return identity
}

test('merchant list sends server criteria, restores URL state, and fits the viewport', async ({
  page,
}) => {
  await setIdentity(page)
  await page.setViewportSize({ width: 320, height: 850 })
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' })
  const requests: URL[] = []
  await page.route(/\/api\/v1\/merchants(?:\?|$)/, (route) => {
    const url = new URL(route.request().url())
    requests.push(url)
    return route.fulfill({
      json: {
        items: [merchant],
        total: 51,
        page: Number(url.searchParams.get('page')),
        page_size: Number(url.searchParams.get('page_size')),
        total_pages: 3,
      },
    })
  })
  await page.goto('/admin/merchants')
  await expect(page.getByRole('heading', { name: 'Merchants' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Cedar Market' })).toBeVisible()
  const search = page.getByRole('searchbox', { name: 'Search by name or keyword' })
  await search.fill('ced')
  await search.fill('cedar')
  await expect(page).toHaveURL(/search=cedar/)
  await expect
    .poll(() =>
      requests
        .filter((url) => url.searchParams.has('search'))
        .map((url) => url.searchParams.get('search')),
    )
    .toEqual(['cedar'])
  await page.getByRole('button', { name: 'Advanced filters' }).click()
  const filters = page.getByRole('dialog', { name: 'Advanced filters' })
  await filters.getByRole('textbox', { name: 'Business type' }).fill('Retail')
  await expect(page).not.toHaveURL(/business_type=/)
  await filters.getByRole('button', { name: 'Cancel' }).click()
  await page.getByRole('button', { name: 'Advanced filters' }).click()
  await expect(filters.getByRole('textbox', { name: 'Business type' })).toHaveValue('')
  await filters.getByRole('textbox', { name: 'Business type' }).fill('Retail')
  await filters.getByRole('button', { name: 'Apply filters' }).click()
  await expect(page).toHaveURL(/business_type=Retail/)
  await page
    .getByRole('button', { name: /Retail/, exact: false })
    .first()
    .click()
  await expect(page).not.toHaveURL(/business_type=/)
  await page.getByRole('combobox', { name: 'Administrative status' }).selectOption('true')
  await page.getByRole('combobox', { name: 'Sort by' }).selectOption('name')
  await expect.poll(() => requests.at(-1)?.searchParams.get('sort_language')).toBe('en')
  await page.getByRole('button', { name: 'Next page' }).click()
  await expect.poll(() => requests.at(-1)?.searchParams.get('page')).toBe('2')
  await page.goBack()
  await expect(page).not.toHaveURL(/page=2/)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
    .analyze()
  expect(result.violations).toEqual([])
  await page.getByRole('banner').getByRole('button', { name: 'العربية' }).click()
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await expect(page.getByRole('link', { name: 'أسواق الأرز' })).toBeVisible()
})

test('wizard validates steps and maps owner conflicts without losing merchant or branch values', async ({
  page,
}) => {
  await setIdentity(page)
  let submitted = 0
  await page.route(/\/api\/v1\/merchants$/, async (route) => {
    submitted += 1
    const body = route.request().postDataJSON()
    expect(body.owner.password).toBe('test-owner-secret')
    expect(body.owner).not.toHaveProperty('confirmation')
    expect(body.first_branch.name_en).toBe('Central Branch')
    expect(body).not.toHaveProperty('subscription')
    await route.fulfill({
      status: 409,
      json: { ...problem('EMAIL_IN_USE'), request_id: 'abcd1234abcd1234' },
    })
  })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/admin/merchants/new')
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByLabel('Name in Arabic')).toBeFocused()
  await page.getByLabel('Name in Arabic').fill('أسواق الأرز')
  await page.getByLabel('Name in English').fill('Cedar Market')
  await expect(page.getByLabel('Merchant slug')).toHaveValue('cedar-market')
  await page.getByLabel('Business type in Arabic').fill('تجزئة')
  await page.getByLabel('Business type in English').fill('Retail')
  await page.getByLabel('Merchant slug').fill('my-cedar-market')
  await page.getByLabel('Name in English').fill('Cedar Market Outlet')
  await expect(page.getByLabel('Merchant slug')).toHaveValue('my-cedar-market')
  await page.getByRole('button', { name: 'Generate from English name' }).click()
  await expect(page.getByLabel('Merchant slug')).toHaveValue('cedar-market-outlet')
  await page.getByLabel('Name in English').fill('Cedar Market')
  await expect(page.getByLabel('Merchant slug')).toHaveValue('cedar-market')
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByLabel('Full name').fill('Fixture Merchant Owner')
  await page.getByLabel('Username').fill('fixture-owner')
  await page.getByLabel('Email').fill('owner@example.com')
  await page.locator('input[name="owner.password"]').fill('test-owner-secret')
  await page.locator('input[name="owner.confirmation"]').fill('test-owner-secret')
  await page
    .getByRole('list', { name: 'Merchant setup progress' })
    .getByRole('button', { name: /Merchant information/ })
    .click()
  await expect(page.getByLabel('Name in English')).toHaveValue('Cedar Market')
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByLabel('Username')).toHaveValue('fixture-owner')
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByLabel('Name in Arabic').fill('الفرع المركزي')
  await page.getByLabel('Name in English').fill('Central Branch')
  await page.getByLabel('Address in Arabic').fill('شارع البلدية')
  await page.getByLabel('Address in English').fill('City Hall Street')
  await page.getByLabel('Latitude').fill('31.5')
  await page.getByRole('button', { name: 'Review details' }).click()
  await expect(page.getByLabel('Longitude')).toBeFocused()
  await page.getByLabel('Longitude').fill('35.1')
  const hours = page.getByRole('group', { name: 'Set hours for several days' })
  await hours.getByRole('checkbox', { name: 'Monday' }).check()
  await hours.getByRole('checkbox', { name: 'Tuesday' }).check()
  await hours.getByLabel('Bulk opening time').fill('22:00')
  await hours.getByLabel('Bulk closing time').fill('02:00')
  await hours.getByRole('button', { name: 'Apply hours to selected days' }).click()
  await page.getByText('Weekly schedule', { exact: true }).click()
  await expect(page.getByText('(next day)', { exact: false })).toHaveCount(2)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  expect(
    (
      await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
        .analyze()
    ).violations,
  ).toEqual([])
  await page.getByRole('button', { name: 'Review details' }).click()
  await expect(page.getByRole('heading', { name: 'Review details' })).toBeVisible()
  await expect(page.getByText('test-owner-secret')).toHaveCount(0)
  expect(submitted).toBe(0)
  await page.getByRole('button', { name: 'Create merchant' }).click()
  await expect(page.getByText('This email address is already in use.')).toBeVisible()
  await expect(page.getByLabel('Email')).toBeFocused()
  await expect(page.getByLabel('Email')).toHaveValue('owner@example.com')
  await expect(page.getByText('abcd1234abcd1234')).toHaveCount(0)
  expect(submitted).toBe(1)
  await page.getByRole('link', { name: 'Cancel' }).click()
  await expect(page.getByRole('alertdialog')).toBeVisible()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Cancel' }).click()
  await expect(page).toHaveURL(/\/new$/)
})

test('translation assists public fields on blur, preserves manual edits, and confirms replacement', async ({
  page,
}) => {
  await setIdentity(page)
  const requests: Array<{ source: string; text: string }> = []
  let release: (() => void) | undefined
  await page.route('**/api/v1/translation-assistance', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { enabled: true } })
    const data = route.request().postDataJSON()
    expect(data).toMatchObject({ field: 'merchant_name', public_content: true })
    requests.push(data)
    if (data.text === 'Book Shop')
      await new Promise<void>((resolve) => {
        release = resolve
      })
    await route
      .fulfill({ json: { text: data.source === 'en' ? 'مكتبة' : 'Independent Book Shop' } })
      .catch(() => undefined)
  })
  await page.goto('/admin/merchants/new')
  await page.getByRole('checkbox', { name: /Use translation suggestions/ }).check()
  const english = page.getByLabel('Name in English')
  const arabic = page.getByLabel('Name in Arabic')
  await english.fill('Book Shop')
  expect(requests).toHaveLength(0)
  await arabic.focus()
  await expect.poll(() => requests.length).toBe(1)
  await arabic.fill('مكتبتي')
  release?.()
  await expect(arabic).toHaveValue('مكتبتي')
  await page.getByRole('button', { name: 'Suggest English' }).first().click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Cancel' }).click()
  expect(requests).toHaveLength(1)
  await page.getByRole('button', { name: 'Suggest English' }).first().click()
  await page.getByRole('button', { name: 'Replace with a suggestion' }).click()
  await expect.poll(() => requests.map(({ source }) => source)).toEqual(['en', 'ar'])
  await expect(english).toHaveValue('Independent Book Shop')
  await expect(page.getByLabel('Merchant slug')).toHaveValue('independent-book-shop')
  await expect(arabic).toHaveValue('مكتبتي')
})

for (const [role, home] of [
  ['SUPER_ADMIN', '/admin'],
  ['MERCHANT_OWNER', '/merchant'],
  ['EMPLOYEE', '/employee'],
] as const) {
  test(`profile edits retain account preferences and update ${role} workspace identity`, async ({
    page,
  }) => {
    const identity = await setIdentity(page, role)
    if (role === 'SUPER_ADMIN') await mockDashboard(page)
    if (role === 'MERCHANT_OWNER') await mockOwnerDashboard(page)
    if (role === 'EMPLOYEE') await mockEmployeeDashboard(page)
    await page.route('**/api/v1/my/merchant', (route) => route.fulfill({ json: merchant }))
    await page.route('**/api/v1/my/merchant/branding', (route) =>
      route.fulfill({ json: { merchant: { name: 'Cedar Market' }, branch: { name: 'North' } } }),
    )
    await page.route('**/api/v1/my/merchant/branding/logo', (route) =>
      route.fulfill({ status: 404 }),
    )
    let changes = 0
    await page.route('**/api/v1/auth/me/email-verification', (route) =>
      route.fulfill({
        status: 202,
        json: {
          challenge_id: '27a43004-cd92-4992-97d9-c222caba7e61',
          delivery: 'accepted',
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          resend_at: new Date(Date.now() + 60_000).toISOString(),
        },
      }),
    )
    await page.route('**/api/v1/auth/me/email-verification/verify', (route) =>
      route.fulfill({ json: { expires_at: new Date(Date.now() + 300_000).toISOString() } }),
    )
    await page.route('**/api/v1/auth/me', async (route) => {
      if (route.request().method() === 'GET') return route.fallback()
      changes += 1
      const username = role === 'EMPLOYEE' ? identity.username : 'updated-user'
      expect(route.request().postDataJSON().username).toBe(username)
      if (changes === 1)
        return route.fulfill({ status: 403, json: problem('INCORRECT_CURRENT_PASSWORD') })
      return route.fulfill({
        json: {
          ...identity,
          full_name: 'Updated user',
          username,
          email: 'new@example.com',
        },
      })
    })
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto(`${home}/account`)
    await page.getByRole('button', { name: 'Edit account information' }).click()
    const information = page.getByRole('region', { name: 'Account information' })
    await expect(information.getByRole('button', { name: 'Save changes' })).toBeDisabled()
    await information.getByLabel('Full name').fill('Updated user')
    if (role === 'EMPLOYEE') {
      await expect(information.getByLabel('Username')).toHaveAttribute('readonly', '')
    } else {
      await information.getByLabel('Username').fill('updated-user')
    }
    await information.getByLabel('Email').fill('new@example.com')
    await expect(information.getByLabel('Current password')).toHaveCount(0)
    await information.getByRole('button', { name: 'Send verification code' }).click()
    await information.getByLabel('Verification code').fill('000042')
    await information.getByRole('button', { name: 'Verify code' }).click()
    await information.getByLabel('Current password').fill('synthetic password')
    await information.getByRole('button', { name: 'Save changes' }).click()
    await expect(information.getByRole('alert')).toHaveText('The current password is incorrect.')
    await information.getByRole('button', { name: 'Save changes' }).click()
    await expect(information.getByText('Updated user')).toBeVisible()
    await expect(information.getByLabel('Current password')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Account menu for Updated user' })).toBeVisible()
    expect(
      await page.locator('html').evaluate((element) => element.style.getPropertyValue('--primary')),
    ).toBe('#0F766E')
    const brand = page.locator('.workspace-sidebar-top .workspace-brand')
    await expect(brand.locator('.workspace-mark')).toHaveCSS('border-radius', '50%')
    await brand.focus()
    await page.keyboard.press('Enter')
    await expect(page).toHaveURL(new RegExp(`${home}$`))
    await expect(page.getByRole('main').getByText('Updated user', { exact: true })).toBeVisible()
    if (role === 'SUPER_ADMIN') {
      await page.getByRole('link', { name: 'Revenue and payments' }).click()
      await expect(
        page.locator(`a[href="/admin/payments?batch_id=${dashboardPayment}"]`),
      ).toBeVisible()
    }
    if (role !== 'SUPER_ADMIN') {
      await page.goto('/admin/merchants')
      await expect(page.getByRole('heading', { name: 'Access denied' })).toBeVisible()
    }
  })
}
