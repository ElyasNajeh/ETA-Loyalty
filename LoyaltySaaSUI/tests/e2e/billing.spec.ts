import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'
import { test } from '../fixtures/mocked-api'
import { fixtureIdentity, problem } from '../fixtures/auth'

const id = '61a0a303-33dc-4a7a-bdeb-7875e7880f4e'
const merchant = '180be3eb-c73e-4554-9026-552f19dd6390'
const branch = '09757338-f190-4057-9168-fbcd1ed571dc'
const dates = { starts_at: '2026-12-22T10:15:00Z', expires_at: '2027-12-22T10:15:00Z' }
const settings = {
  annual_base_price: '400.00',
  annual_extra_branch_price: '200.00',
  semiannual_base_price: '250.00',
  semiannual_extra_branch_price: '150.00',
  default_trial_days: 14,
  auto_pricing_max_branches: 5,
  currency: 'USD',
  updated_at: dates.starts_at,
}
const paginated = <Row>(items: readonly Row[]) => ({
  items,
  page: 1,
  page_size: 20,
  total: items.length,
  total_pages: items.length ? 1 : 0,
})
const identity = fixtureIdentity()
const shop = {
  id: merchant,
  name: 'Cedar Market',
  name_en: 'Cedar Market',
  name_ar: 'سوق الأرز',
  slug: 'cedar-market',
  is_active: true,
  logo: null,
}
const shopPath = `/admin/merchants/${merchant}/subscription`
const quote = {
  ...dates,
  subscription_type: 'ANNUAL',
  payment_type: 'NEW_SUBSCRIPTION',
  original_price: '400.00',
  final_price: '400.00',
  discount: '0.00',
  branch_count: 1,
  quote: 'a'.repeat(64),
  quoted_at: dates.starts_at,
  valid_until: '2026-12-22T10:25:00Z',
  custom_pricing_required: false,
  future_upgrade: false,
  other_prepaid_periods: [],
}

async function admin(page: Page, language = 'en', theme = 'light') {
  await page.addInitScript(
    ({ account, language, theme }) =>
      localStorage.setItem(
        `loyaltysaas.preferences.v1.account.${account}`,
        JSON.stringify({ language, theme, primary: '#1E3A5F' }),
      ),
    { account: identity.id, language, theme },
  )
  await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: identity }))
}

test('pricing shows exact live totals and requires a versioned save confirmation', async ({
  page,
}) => {
  await admin(page)
  let count = 0
  await page.route('**/api/v1/subscriptions/settings', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: settings })
    count++
    expect(route.request().postDataJSON()).toMatchObject({
      annual_base_price: '410.50',
      expected_updated_at: settings.updated_at,
      auto_pricing_max_branches: 5,
    })
    await route.fulfill({
      json: { ...settings, annual_base_price: '410.50', updated_at: dates.expires_at },
    })
  })
  await page.goto('/admin/subscriptions/pricing')
  const annual = page.getByRole('textbox', { name: 'Annual first branch (USD)', exact: true })
  await annual.fill('410.501')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(annual).toBeFocused()
  await annual.fill('410.50')
  await expect(page.getByText('$610.50', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Save changes' }).click()
  expect(count).toBe(0)
  await page.getByRole('alertdialog').getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText('Pricing settings saved.')).toBeVisible()
  expect(count).toBe(1)
})

test('subscription reminders are cumulative and preserve server filters and RTL layout', async ({
  page,
}) => {
  await admin(page, 'ar', 'dark')
  await page.setViewportSize({ width: 390, height: 844 })
  const requests: URL[] = []
  await page.route('**/api/v1/subscriptions/branches/summary?**', (route) =>
    route.fulfill({
      json: {
        active: 1,
        trial: 0,
        expired: 1,
        inactive: 0,
        administratively_disabled: 0,
        upcoming: { 1: 0, 3: 1, 7: 1, 14: 1, 30: 1 },
      },
    }),
  )
  await page.route(/\/api\/v1\/subscriptions\/branches\?/, (route) => {
    requests.push(new URL(route.request().url()))
    return route.fulfill({
      json: paginated([
        {
          ...shop,
          merchant_id: merchant,
          branch_id: branch,
          branch_name: 'Main Office',
          branch_name_en: 'Main Office',
          branch_name_ar: 'الفرع الرئيسي',
          merchant_active: true,
          prepaid_starts_at: null,
          subscription_type: 'ANNUAL',
          status: 'ACTIVE',
          ...dates,
          coverage_ends_at: dates.expires_at,
          original_price: '400.00',
          final_price: '350.00',
          whatsapp_phone: '+970599123456',
          branch_count: 1,
          remaining_days: 2,
        },
      ]),
    })
  })
  await page.goto('/admin/subscriptions')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  const draft = page.getByRole('link', { name: 'فتح مسودة واتساب' })
  const link = new URL((await draft.getAttribute('href')) ?? '')
  expect(link.origin).toBe('https://wa.me')
  expect(link.searchParams.get('text')).toContain('سوق الأرز')
  await page.getByText('تذكيرات الانتهاء', { exact: true }).click()
  await page
    .getByRole('button', { name: /خلال .* يومًا/ })
    .first()
    .click()
  await expect.poll(() => requests.at(-1)?.searchParams.get('remaining_days_max')).toBe('1')
  await expect(page).toHaveURL(/remaining_days_max=1/)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  expect(
    (
      await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
        .analyze()
    ).violations,
  ).toEqual([])
})

test('paid checkout previews a custom price and retries the same payment after an ambiguous response', async ({
  page,
}) => {
  await admin(page)
  await page.route(`**/api/v1/merchants/${merchant}`, (route) => route.fulfill({ json: shop }))
  await page.route(`**/api/v1/merchants/${merchant}/subscription/branches/${branch}`, (route) =>
    route.fulfill({
      json: {
        merchant_id: merchant,
        status: 'INACTIVE',
        period: null,
        branch: {
          id: branch,
          name: 'Main Office',
          name_en: 'Main Office',
          name_ar: 'الفرع الرئيسي',
          is_active: true,
        },
        merchant_active: true,
        prepaid_starts_at: null,
        coverage_ends_at: null,
        remaining_days: null,
        purchase_type: 'NEW_SUBSCRIPTION',
        trial_allowed: true,
        extension_allowed: false,
        business_date: '2026-12-22',
      },
    }),
  )
  await page.route(/\/api\/v1\/subscriptions\/periods\?/, (route) =>
    route.fulfill({ json: paginated([]) }),
  )
  await page.route('**/subscription/purchase/preview', async (route) => {
    expect(route.request().postDataJSON()).toMatchObject({
      agreed_price: '325.50',
      subscription_type: 'SEMI_ANNUAL',
      branch_ids: [branch],
    })
    await route.fulfill({ json: { ...quote, final_price: '325.50' } })
  })
  const submissions: unknown[] = []
  await page.route('**/subscription/purchase', async (route) => {
    submissions.push(route.request().postDataJSON())
    if (submissions.length === 1)
      return route.fulfill({ status: 503, json: problem('SERVICE_UNAVAILABLE') })
    await route.fulfill({ status: 201, json: { payment: { id }, subscription: { id } } })
  })
  let downloads = 0
  await page.route(`**/api/v1/subscriptions/payments/${id}/receipt`, async (route) => {
    if (++downloads === 1)
      return route.fulfill({ status: 503, json: problem('SERVICE_UNAVAILABLE') })
    await route.fulfill({ contentType: 'application/pdf', body: '%PDF-1.4 mock' })
  })
  await page.goto(`${shopPath}/branches/${branch}`)
  await page.getByRole('button', { name: 'Activate subscription' }).click()
  await page.getByRole('combobox', { name: /^Plan/ }).selectOption('SEMI_ANNUAL')
  await page.getByRole('checkbox', { name: 'Custom pricing' }).check()
  await page.getByLabel('Agreed price (USD)').fill('325.50')
  await page.getByLabel('Payment method').selectOption('BANK_TRANSFER')
  const paidOn = page.getByLabel('Actual payment date')
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(page.getByText('$325.50')).toBeVisible()
  await paidOn.fill('2026-12-23')
  await page.getByRole('button', { name: 'Review payment' }).click()
  await expect(paidOn).toHaveAttribute('aria-invalid', 'true')
  await expect(page.getByText('Enter a valid payment date on or before today.')).toBeVisible()
  await expect(page.getByRole('alertdialog')).toHaveCount(0)
  await paidOn.fill('2026-12-20')
  await page.getByRole('button', { name: 'Review payment' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Record payment' }).click()
  await page.getByRole('button', { name: 'Retry same confirmation' }).click()
  await expect(page.getByRole('button', { name: 'Download receipt' })).toBeVisible()
  expect(submissions).toHaveLength(2)
  expect(submissions[0]).toEqual(submissions[1])
  expect(submissions[0]).toMatchObject({
    payment: { paid_at: '2026-12-20', method: 'BANK_TRANSFER' },
  })
  await page.getByRole('button', { name: 'Download receipt' }).click()
  await expect(
    page.getByText('The receipt couldn’t be downloaded. You can retry the download.'),
  ).toBeVisible()
  const downloading = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download receipt' }).click()
  expect((await downloading).suggestedFilename()).toBe(`ETA-${id}.pdf`)
})

test('batch preview identifies an ineligible branch and requires a fresh preview after removal', async ({
  page,
}) => {
  await admin(page)
  const stores = [
    { id: branch, name: 'Main Office', is_active: true },
    { id, name: 'North Branch', is_active: true },
    { id: '75ca163b-350b-4a28-84f5-3eb9587e9eac', name: 'South Branch', is_active: true },
  ] as const
  await page.route(`**/api/v1/merchants/${merchant}`, (route) => route.fulfill({ json: shop }))
  await page.route('**/api/v1/subscriptions/branches?**', (route) =>
    route.fulfill({ json: paginated([]) }),
  )
  await page.route(
    (url) => url.pathname === '/api/v1/subscriptions/branches/summary',
    (route) =>
      route.fulfill({
        json: {
          active: 0,
          trial: 0,
          expired: 0,
          inactive: stores.length,
          administratively_disabled: 0,
          upcoming: { 1: 0, 3: 0, 7: 0, 14: 0, 30: 0 },
        },
      }),
  )
  await page.route('**/subscription/workspace', (route) =>
    route.fulfill({ json: { business_date: '2026-12-22' } }),
  )
  await page.route('**/subscription/branches?**', (route) =>
    route.fulfill({ json: paginated(stores) }),
  )
  await page.route('**/subscription/purchase/batch/preview', (route) => {
    const { branches } = route.request().postDataJSON()
    const selected = stores.filter((store) =>
      branches.some((entry: { branch_id: string }) => entry.branch_id === store.id),
    )
    return route.fulfill({
      json: {
        total: selected.includes(stores[2]) ? null : '600.00',
        branches: selected.map((store) => ({
          branch: store,
          status: 'INACTIVE',
          current_expiration: null,
          quote:
            store === stores[2]
              ? null
              : store === stores[0]
                ? quote
                : { ...quote, original_price: '200.00', final_price: '200.00' },
          issue: store === stores[2] ? 'PREPAID_COVERAGE_CONFLICT' : null,
        })),
      },
    })
  })
  await page.goto(shopPath)
  await page.getByRole('button', { name: 'Process multiple branches' }).click()
  for (const { name } of stores) await page.getByRole('checkbox', { name }).check()
  const preview = page.getByRole('button', { name: 'Preview', exact: true })
  const review = page.getByRole('button', { name: 'Review payment' })
  await preview.click()
  const ineligible = page.getByRole('listitem').filter({
    hasText: 'These dates overlap prepaid coverage.',
  })
  await expect(ineligible).toContainText('South Branch')
  await expect(review).toBeDisabled()
  await page.getByRole('checkbox', { name: /South Branch/ }).uncheck()
  await expect(review).toBeDisabled()
  await preview.click()
  await expect(ineligible).toHaveCount(0)
  await expect(review).toBeEnabled()
})
