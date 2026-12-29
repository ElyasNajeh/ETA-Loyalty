import AxeBuilder from '@axe-core/playwright'
import { expect } from '@playwright/test'
import { test } from '../fixtures/mocked-api'
import { fixtureIdentity } from '../fixtures/auth'

const actor = fixtureIdentity()
const merchant = '180be3eb-c73e-4554-9026-552f19dd6390'
const resource = '61a0a303-33dc-4a7a-bdeb-7875e7880f4e'
const timestamp = '2026-12-24T08:00:00Z'
const record = {
  id: resource,
  merchant_id: merchant,
  merchant_name: 'Cedar Market',
  merchant_name_en: 'Cedar Market',
  merchant_name_ar: 'سوق الأرز',
  created_at: timestamp,
  updated_at: timestamp,
}
const pageResult = <T>(items: T[]) => ({
  items,
  page: 1,
  page_size: 20,
  total: items.length,
  total_pages: items.length ? 1 : 0,
})

test.beforeEach(async ({ page }) => {
  await page.addInitScript(
    (id) =>
      localStorage.setItem(
        `loyaltysaas.preferences.v1.account.${id}`,
        JSON.stringify({ language: 'en', theme: 'light', primary: '#1E3A5F' }),
      ),
    actor.id,
  )
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: actor }))
})

test('wallet distinguishes provider evidence and confirms a targeted job retry', async ({
  page,
}) => {
  await page.route('**/api/v1/admin/wallet/summary*', (route) =>
    route.fulfill({
      json: {
        apple_enabled: false,
        apple_ready: false,
        google_enabled: true,
        google_ready: true,
        apns_enabled: false,
        worker_status: 'OPERATIONAL',
        apple_records: 0,
        apple_registered: 0,
        google_records: 1,
        google_links: 1,
        google_reported_saved: 0,
        pending: 0,
        completed: 0,
        failed: 1,
      },
    }),
  )
  await page.route('**/api/v1/admin/wallet/records?**', (route) =>
    route.fulfill({
      json: pageResult([
        {
          ...record,
          provider: 'GOOGLE',
          customer_id: merchant,
          branch_id: merchant,
          observation: 'NOT_REPORTED',
          save_link_generated: true,
        },
      ]),
    }),
  )
  let retries = 0
  await page.route('**/api/v1/admin/wallet/jobs?**', (route) => {
    expect(new URL(route.request().url()).searchParams.get('record_id')).toBe(resource)
    return route.fulfill({
      json: pageResult([
        {
          ...record,
          record_id: resource,
          provider: 'GOOGLE',
          kind: 'OBJECT_SYNC',
          status: retries ? 'PENDING' : 'FAILED',
          attempts: 5,
          error: retries ? null : 'GOOGLE_ACCESS_DENIED',
          next_attempt_at: timestamp,
          can_retry: !retries,
        },
      ]),
    })
  })
  await page.route(`**/api/v1/admin/wallet/jobs/${resource}/retry`, (route) => {
    retries++
    return route.fulfill({ status: 204 })
  })
  await page.goto('/admin/wallet')
  await page.setViewportSize({ width: 1440, height: 950 })
  await expect(page.getByText('Save link generated', { exact: true })).toBeVisible()
  await expect(
    page.getByRole('table').getByText('No registration reported', { exact: true }),
  ).toBeVisible()
  expect((await page.getByRole('table').boundingBox())?.width).toBeGreaterThan(1000)
  await page.getByRole('button', { name: 'Update history' }).click()
  await expect(page).toHaveURL(/record_id=/)
  await page.getByRole('button', { name: 'Try again' }).click()
  expect(retries).toBe(0)
  await page.getByRole('alertdialog').getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByText('Wallet update queued.')).toBeVisible()
  expect(retries).toBe(1)
})

test('marketing shows campaign content and provider restrictions on a narrow screen', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const campaign = {
    ...record,
    title: 'December rewards',
    title_en: 'December rewards',
    title_ar: 'مكافآت ديسمبر',
    target_type: 'BY_BRANCH',
    target_branch_id: merchant,
    branch_name: 'First branch',
    status: 'DRAFT',
    scheduled_at: null,
    started_at: null,
    completed_at: null,
    daily_limit: 3,
    recipients: 0,
    accepted: 0,
    skipped: 0,
    failed: 0,
    pending: 0,
    error: null,
  }
  await page.route('**/api/v1/admin/marketing/summary?**', (route) =>
    route.fulfill({
      json: { states: { DRAFT: 1 }, recipient_states: {}, merchant_daily_limit: null },
    }),
  )
  await page.route('**/api/v1/admin/marketing/campaigns?**', (route) =>
    route.fulfill({ json: pageResult([campaign]) }),
  )
  await page.route(`**/api/v1/admin/marketing/campaigns/${resource}`, (route) =>
    route.fulfill({
      json: {
        ...campaign,
        message_en: 'Sample content',
        message_ar: 'نص تجريبي',
        failure_counts: {},
      },
    }),
  )
  await page.goto('/admin/marketing')
  await page.getByRole('button', { name: 'December rewards' }).click()
  await expect(page.getByText('Sample content')).toBeVisible()
  await expect(page.getByText('نص تجريبي')).toHaveAttribute('dir', 'rtl')
  await expect(page.getByText(/requires verified permission/)).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  expect(
    (
      await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
        .analyze()
    ).violations,
  ).toEqual([])
  await page.setViewportSize({ width: 1440, height: 950 })
  await expect(page.getByRole('table', { name: 'Campaigns' })).toBeVisible()
  expect(
    (await page.getByRole('table', { name: 'Campaigns' }).boundingBox())?.width,
  ).toBeGreaterThan(1000)
})

test('wallet enrollment renders the official Google badge and rejects an untrusted save URL', async ({
  page,
}) => {
  const code = 'a'.repeat(32)
  await page.setViewportSize({ width: 320, height: 880 })
  let completeIdentity = () => {}
  const pendingIdentity = new Promise<void>((resolve) => {
    completeIdentity = resolve
  })
  await page.route('**/api/v1/auth/me', async (route) => {
    await pendingIdentity
    await route.fulfill({ json: actor })
  })
  await page.addInitScript(() =>
    localStorage.setItem(
      'loyaltysaas.preferences.v1.device',
      JSON.stringify({ language: 'en', theme: 'light', primary: '#1E3A5F' }),
    ),
  )
  await page.route(`**/api/v1/public/customers/enroll/${code}`, (route) =>
    route.request().method() === 'POST'
      ? (() => {
          expect(route.request().postDataJSON()).toMatchObject({
            date_of_birth: '1990-03-30',
            promotional_consent: true,
            consent_language: 'en',
            consent_version: 'promotional-v1',
          })
          return route.fulfill({ status: 202, json: { message: '' } })
        })()
      : route.fulfill({
          json: {
            merchant_slug: 'cedar-market',
            merchant_name: 'Cedar Market',
            merchant_name_en: null,
            merchant_name_ar: null,
            branch_name: 'Main branch',
            branch_name_en: null,
            branch_name_ar: null,
            has_merchant_logo: false,
            consent_version: 'promotional-v1',
          },
        }),
  )
  await page.route('**/api/v1/public/wallet/capabilities', (route) =>
    route.fulfill({ json: { apple_available: false, google_available: true } }),
  )
  await page.route('**/api/v1/public/customers/wallet-session', (route) =>
    route.fulfill({
      json: {
        merchant_slug: 'cedar-market',
        merchant_name: 'Cedar Market',
        points: '0',
        qr_code_data_uri: 'data:image/png;base64,AA==',
        promotional_consent: true,
      },
    }),
  )
  await page.route('**/api/v1/public/customers/google-wallet/cedar-market', (route) =>
    route.fulfill({ json: { save_url: 'https://untrusted.example/gp/v/save/a.b.c' } }),
  )
  await page.route('**/api/v1/public/customers/wallet-session/promotional-consent', (route) => {
    expect(route.request().method()).toBe('DELETE')
    expect(route.request().postData()).toBeNull()
    return route.fulfill({ status: 204 })
  })
  await page.goto(`/enroll/${code}`)
  await page.getByLabel('Full name').fill('Test Customer')
  await page.getByLabel('Phone number').fill('+12025550140')
  await page.getByRole('textbox', { name: 'Day' }).fill('30')
  await page.getByRole('textbox', { name: 'Month' }).fill('03')
  await page.getByRole('textbox', { name: 'Year' }).fill('1990')
  const consent = page.getByRole('checkbox', { name: /I agree to receive/ })
  await expect(consent).not.toBeChecked()
  await consent.check()
  const identity = page.waitForResponse('**/api/v1/auth/me')
  completeIdentity()
  await identity
  await expect(page.getByLabel('Full name')).toHaveValue('Test Customer')
  await page.getByRole('button', { name: 'Join program' }).click()
  await page.getByRole('button', { name: 'Continue to your card' }).click()
  const add = page.getByRole('button', { name: 'Add to Google Wallet' })
  await expect(page.getByRole('combobox', { name: 'Device for Wallet' })).toHaveValue('')
  await expect(add).toHaveCount(0)
  await page.getByRole('combobox', { name: 'Device for Wallet' }).selectOption('google')
  await expect(add.locator('img')).toHaveJSProperty('complete', true)
  expect(
    await add.locator('img').evaluate((element: HTMLImageElement) => element.naturalWidth),
  ).toBeGreaterThan(0)
  await add.click()
  await expect(page.getByRole('alert')).toContainText('Your card could not be opened')
  await expect(page).toHaveURL(new RegExp(`/enroll/${code}$`))
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await page.getByRole('button', { name: 'Turn off promotional updates' }).click()
  await expect(page.getByRole('status')).toHaveText('Promotional updates have been turned off.')
  await expect(page.getByText('Points balance: 0')).toBeVisible()
})

test('browser card keeps its local QR and renders the original localized Apple artwork', async ({
  page,
}) => {
  await page.addInitScript(() =>
    Object.defineProperty(navigator, 'userAgent', { value: 'Mozilla/5.0 (iPhone)' }),
  )
  await page.route('**/api/v1/public/wallet/capabilities', (route) =>
    route.fulfill({ json: { apple_available: true, google_available: false } }),
  )
  await page.route('**/api/v1/public/customers/wallet-session', (route) =>
    route.fulfill({
      json: {
        merchant_slug: 'cedar-market',
        merchant_name: 'Cedar Market',
        merchant_name_ar: 'سوق الأرز',
        merchant_name_en: 'Cedar Market',
        points: '125',
        qr_code_data_uri:
          'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/X2kAAAAASUVORK5CYII=',
      },
    }),
  )
  await page.goto('/wallet')
  await page.getByRole('button', { name: 'English' }).click()
  await page.getByRole('button', { name: 'Continue to your card' }).click()
  const apple = page.getByRole('button', { name: 'Add to Apple Wallet' })
  await expect(apple.locator('img')).toHaveAttribute('src', /apple-en/)
  await expect(apple.locator('..')).toHaveAttribute(
    'action',
    '/api/v1/public/customers/apple-wallet/cedar-market',
  )
  await expect(page.getByRole('img', { name: 'Loyalty card QR code' })).toBeVisible()
  await page.getByRole('button', { name: /العربية/ }).click()
  await expect(page.locator('form img')).toHaveAttribute('src', /apple-ar/)
  await expect(page.getByRole('heading', { name: 'سوق الأرز' })).toBeVisible()
})
