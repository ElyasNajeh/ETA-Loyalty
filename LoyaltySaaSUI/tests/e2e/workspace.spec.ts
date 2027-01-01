import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'
import type { Identity, Role } from '../../src/features/auth/contracts'
import { fixtureIdentity, problem } from '../fixtures/auth'
import {
  east,
  fixturePage,
  ownerBranches,
  phaseTwoCustomerReport,
  phaseTwoDetail,
  phaseTwoLoyaltyReport,
  phaseTwoTransaction,
} from '../fixtures/merchant-workspace'
import {
  mockDashboard,
  mockEmployeeDashboard,
  mockOwnerDashboard,
  test,
} from '../fixtures/mocked-api'

const merchant = { name: 'Cedar Market', name_ar: 'أسواق الأرز', name_en: 'Cedar Market' }
const branch = { name: 'Old Town', name_ar: 'البلدة القديمة', name_en: 'Old Town' }
const workspaceBase = { SUPER_ADMIN: '/admin', MERCHANT_OWNER: '/merchant', EMPLOYEE: '/employee' }

async function workspaceFixture(
  page: Page,
  role: Role,
  language: 'ar' | 'en' = 'en',
  permissions?: string[],
) {
  const identity = { ...fixtureIdentity(role), ...(permissions && { permissions }) }
  const requests = { identity: 0, branding: 0 }
  if (role === 'SUPER_ADMIN') await mockDashboard(page)
  if (role === 'MERCHANT_OWNER') await mockOwnerDashboard(page)
  if (role === 'EMPLOYEE') await mockEmployeeDashboard(page)
  await page.addInitScript(
    ({ id, language }) => {
      const key = `loyaltysaas.preferences.v1.account.${id}`
      if (!localStorage.getItem(key))
        localStorage.setItem(key, JSON.stringify({ language, theme: 'system' }))
    },
    { id: identity.id, language },
  )
  await page.route('**/api/v1/auth/me', (route) => {
    requests.identity++
    return route.fulfill({ json: identity })
  })
  await page.route('**/api/v1/my/merchant', (route) => {
    requests.branding++
    return route.fulfill({ json: { ...merchant, logo: 'managed-asset' } })
  })
  await page.route('**/api/v1/my/merchant/branding', (route) => {
    requests.branding++
    return route.fulfill({ json: { merchant, branch } })
  })
  await page.route(/\/api\/v1\/my\/merchant\/(?:branding\/)?logo$/, (route) =>
    route.fulfill({ status: 404 }),
  )
  return requests
}

test('desktop navigation keeps its shell and branding query while settings routes change', async ({
  page,
}) => {
  const requests = await workspaceFixture(page, 'MERCHANT_OWNER')
  await page.setViewportSize({ width: 1440, height: 1000 })
  await page.goto('/merchant')
  const nav = page.getByRole('navigation', { name: 'Workspace navigation' })
  await expect(nav.getByRole('link', { name: 'Dashboard', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await expect(page.getByRole('main').getByText('Cedar Market')).toBeVisible()
  const operations = nav.getByRole('button', { name: 'Loyalty and operations' })
  await operations.click()
  await expect(operations).toHaveAttribute('aria-expanded', 'false')
  await expect(nav.getByRole('link', { name: 'Loyalty Program' })).toHaveCount(0)
  await operations.click()
  await expect(operations).toHaveAttribute('aria-expanded', 'true')
  await expect(page.locator('.workspace-mark img')).toHaveCount(0)
  await page
    .getByRole('banner')
    .evaluate((header) => header.setAttribute('data-stability-test', 'mounted'))
  await page.getByRole('button', { name: 'Collapse sidebar' }).click()
  const settings = nav.getByRole('link', { name: 'Settings', exact: true })
  await expect(nav.getByRole('link', { name: /Account settings|Appearance/ })).toHaveCount(0)
  await settings.focus()
  await expect(settings.locator('.workspace-nav-tooltip')).toBeVisible()
  await settings.press('Enter')
  await expect(settings).toHaveAttribute('aria-current', 'page')
  const tabs = page.getByRole('main').getByRole('navigation', { name: 'Settings' })
  await expect(tabs.getByRole('link')).toHaveCount(3)
  await tabs.getByRole('link', { name: 'Appearance' }).click()
  await expect(tabs.getByRole('link', { name: 'Appearance' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await expect(page).toHaveURL(/\/merchant\/settings\?tab=appearance$/)
  await expect(page.getByRole('banner')).toHaveAttribute('data-stability-test', 'mounted')
  expect(requests).toEqual({ identity: 1, branding: 1 })
  await page.reload()
  await expect(page.getByRole('button', { name: 'Expand sidebar' })).toBeVisible()
  await page.getByRole('button', { name: 'Expand sidebar' }).click()
  await expect(page.getByRole('button', { name: 'Collapse sidebar' })).toBeVisible()
})

test('RTL drawer traps keyboard focus, closes on Escape and navigates from a tablet', async ({
  page,
}) => {
  await workspaceFixture(page, 'EMPLOYEE', 'ar')
  await page.setViewportSize({ width: 390, height: 850 })
  await page.goto('/employee')
  const trigger = page.getByRole('button', { name: 'فتح التنقل' })
  await trigger.focus()
  await page.keyboard.press('Enter')
  const drawer = page.getByRole('dialog', { name: 'التنقل في مساحة العمل' })
  await expect(drawer).toBeVisible()
  await expect(drawer.getByRole('button', { name: 'إغلاق التنقل' })).toBeFocused()
  expect((await drawer.boundingBox())?.x).toBeGreaterThan(0)
  await expect(drawer.getByText('أسواق الأرز', { exact: true })).toBeVisible()
  await page.keyboard.press('Shift+Tab')
  await expect(drawer.getByRole('link', { name: 'الإعدادات', exact: true })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(drawer.getByRole('button', { name: 'إغلاق التنقل' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
  await expect(trigger).toBeFocused()
  await page.setViewportSize({ width: 768, height: 900 })
  await trigger.click()
  await drawer.getByRole('link', { name: 'الإعدادات', exact: true }).click()
  await expect(drawer).toBeHidden()
  await expect(page.getByRole('main')).toBeFocused()
  await expect(page.getByRole('main').getByText('البلدة القديمة', { exact: true })).toBeVisible()
})

test('the account menu reaches the existing password form and reuses the all-device confirmation', async ({
  page,
}) => {
  await workspaceFixture(page, 'SUPER_ADMIN')
  let requests = 0
  await page.route('**/api/v1/auth/logout-all', (route) => {
    requests++
    return route.fulfill({ status: 204 })
  })
  await page.goto('/admin')
  const menu = page.getByRole('button', { name: 'Account menu' })
  await menu.focus()
  await menu.press('Enter')
  await page.getByRole('link', { name: 'Change password' }).click()
  await expect(page).toHaveURL(/\/admin\/settings\?tab=account#change-password$/)
  await expect(page.locator('#change-password')).toBeFocused()
  await expect(page.locator('input[name="current_password"]')).toHaveCount(1)
  await menu.click()
  await page.locator('[popover]').getByRole('button', { name: 'Sign out on all devices' }).click()
  const confirmation = page.getByRole('alertdialog')
  await expect(confirmation.getByRole('button', { name: 'Cancel' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(menu).toBeFocused()
  expect(requests).toBe(0)
  await menu.click()
  await page.locator('[popover]').getByRole('button', { name: 'Sign out on all devices' }).click()
  await confirmation.getByRole('button', { name: 'Sign out on all devices' }).click()
  await expect(page).toHaveURL(/\/login$/)
  expect(requests).toBe(1)
})

test('branding failures can be retried without clearing the workspace identity', async ({
  page,
}) => {
  await workspaceFixture(page, 'EMPLOYEE')
  let recovered = false
  await page.route('**/api/v1/my/merchant/branding', (route) =>
    route.fulfill(
      recovered
        ? { json: { merchant, branch } }
        : { status: 503, json: problem('SERVICE_UNAVAILABLE'), headers: { 'Retry-After': '1' } },
    ),
  )
  await page.goto('/employee')
  await expect(page.getByText('Workspace details are unavailable')).toBeVisible()
  await expect(page.getByRole('main').getByText('Test fixture-admin')).toBeVisible()
  recovered = true
  await page.getByRole('button', { name: 'Try again', exact: true }).click()
  await expect(page.getByRole('main').getByText('Cedar Market')).toBeVisible()
  await expect(page.getByRole('main').getByText('Old Town')).toBeVisible()
})

test('standalone appearance previews are gone and invalid workspace paths keep the shell', async ({
  page,
}) => {
  await workspaceFixture(page, 'SUPER_ADMIN')
  for (const path of ['/appearance', '/admin/appearance']) {
    await page.goto(path)
    await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Live preview' })).toHaveCount(0)
  }
  await expect(page.getByRole('banner')).toBeVisible()
  await page.goto('/admin/account/appearance')
  await expect(page.getByRole('heading', { name: 'Live preview' })).toBeVisible()
})

test('a settings chunk failure keeps the header and navigation available', async ({ page }) => {
  await workspaceFixture(page, 'SUPER_ADMIN')
  await page.route(
    /\/(?:assets\/appearance-page-[^/]+\.js|src\/features\/preferences\/appearance-page\.tsx)(?:\?.*)?$/,
    (route) => route.abort(),
  )
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  const navigation = page.getByRole('navigation', { name: 'Workspace navigation' })
  await navigation.getByRole('link', { name: 'Settings', exact: true }).click()
  await page.getByRole('main').getByRole('link', { name: 'Appearance', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Something went wrong' })).toBeVisible()
  await expect(navigation).toBeVisible()
  await expect(page.getByRole('button', { name: 'Account menu' })).toBeVisible()
  await page.getByRole('link', { name: 'Back to your workspace' }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
})

test('switching merchant accounts isolates branding and the saved desktop sidebar', async ({
  page,
}) => {
  await mockOwnerDashboard(page)
  await page.setViewportSize({ width: 1280, height: 900 })
  const first = fixtureIdentity('MERCHANT_OWNER', 'first-owner')
  const second = {
    ...fixtureIdentity('MERCHANT_OWNER', 'second-owner'),
    merchant_id: 'another-merchant',
  }
  let current: Identity | undefined = first
  await page.route('**/api/v1/auth/me', (route) =>
    route.fulfill(
      current ? { json: current } : { status: 401, json: problem('AUTHENTICATION_REQUIRED') },
    ),
  )
  await page.route('**/api/v1/auth/logout', (route) => {
    current = undefined
    return route.fulfill({ status: 204 })
  })
  await page.route('**/api/v1/auth/login', (route) => {
    current = second
    return route.fulfill({ json: current })
  })
  await page.route('**/api/v1/my/merchant', (route) =>
    route.fulfill({
      json:
        current?.id === first.id
          ? { ...merchant, logo: null }
          : { name: 'Olive Market', name_ar: 'أسواق الزيتون', name_en: 'Olive Market', logo: null },
    }),
  )
  await page.goto('/merchant')
  await page.getByRole('banner').getByText('English', { exact: true }).click()
  await expect(page.getByRole('main').getByText('Cedar Market')).toBeVisible()
  await page.getByRole('button', { name: 'Collapse sidebar' }).click()
  await page.getByRole('button', { name: 'Account menu' }).click()
  await page.locator('[popover]').getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.getByText('English', { exact: true }).click()
  await page.getByLabel('Username').fill(second.username)
  await page.locator('input[name="password"]').fill('fixture password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('main').getByText('أسواق الزيتون')).toBeVisible()
  await expect(page.getByText('Cedar Market')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'طيّ الشريط الجانبي' })).toBeVisible()
})

const viewports = [320, 375, 390, 430, 768, 1024, 1280, 1440, 1920]
const roles: Role[] = ['SUPER_ADMIN', 'MERCHANT_OWNER', 'EMPLOYEE']
for (const [index, width] of viewports.entries()) {
  const role = roles[index % roles.length] ?? 'SUPER_ADMIN'
  const language = index % 2 === 0 ? 'ar' : 'en'
  const colorScheme = index % 2 === 0 ? 'dark' : 'light'
  test(`workspace fits ${width}px for ${role}, ${language}, ${colorScheme}`, async ({ page }) => {
    await workspaceFixture(page, role, language)
    await page.setViewportSize({ width, height: 950 })
    await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' })
    await page.goto(`${workspaceBase[role]}/account/appearance`)
    await expect(
      page.getByRole('heading', { name: language === 'ar' ? 'المظهر' : 'Appearance', exact: true }),
    ).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('dir', language === 'ar' ? 'rtl' : 'ltr')
    await expect(page.locator('html')).toHaveAttribute('data-theme', colorScheme)
    if (width === 320) {
      await page.getByText('الخلفية', { exact: true }).click()
      const picker = page.getByRole('group', { name: 'الخلفية', exact: true })
      await picker.getByRole('slider', { name: 'التشبّع', exact: true }).press('Home')
      const color = picker.getByRole('slider', { name: 'السطوع', exact: true })
      await color.press('End')
      await expect(page.getByText(/تباين هذا اللون غير كافٍ/)).toBeVisible()
      expect(
        await color.evaluate((input) => {
          const field = input.parentElement?.getBoundingClientRect()
          const bounds = input.getBoundingClientRect()
          return field !== undefined && bounds.left >= field.left && bounds.right <= field.right
        }),
      ).toBe(true)
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    )
    const result = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
    expect(result.violations).toEqual([])
  })
}

test('employee quick service uses the redemption grant and only the assigned branch', async ({
  page,
}) => {
  const identity = fixtureIdentity('EMPLOYEE')
  await workspaceFixture(page, 'EMPLOYEE', 'en', ['rewards.redeem'])
  let lookups = 0
  const customer = { id: 'b84ad03d-83be-4bd6-9ec1-8141ba7952b7', full_name: 'Service Customer' }
  await page.route('**/api/v1/my/rewards/customer-lookup', (route) => {
    lookups++
    expect(route.request().postDataJSON()).toEqual({ loyalty_code: 'a'.repeat(32), page_size: 1 })
    return route.fulfill({
      json: { items: [customer], total: 1, page: 1, page_size: 1, total_pages: 1 },
    })
  })
  await page.route('**/api/v1/my/rewards/redemptions/preview', (route) => {
    expect(route.request().postDataJSON()).toMatchObject({
      customer_id: customer.id,
      branch_id: identity.branch_id,
    })
    return route.fulfill({
      json: { customer, points_balance: 7, redeemable_balance: 7, rewards: { items: [] } },
    })
  })
  await page.goto('/employee')
  await expect(
    page.getByRole('link', { name: 'Quick Customer Service', exact: true }),
  ).toBeVisible()
  await expect(page.getByRole('link', { name: 'Marketing', exact: true })).toHaveCount(0)
  await page.getByRole('link', { name: 'Quick Customer Service', exact: true }).click()
  await page.locator('input[name=loyalty_code]').fill('a'.repeat(32))
  await page.locator('input[name=loyalty_code]').press('Enter')
  await expect(page.getByRole('heading', { name: customer.full_name })).toBeVisible()
  await expect(page.getByText(/Points available to redeem/)).toContainText('7')
  await expect(page.getByRole('button', { name: 'Earn points', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Scan next customer' }).click()
  await expect(page.locator('input[name=loyalty_code]')).toHaveValue('')
  expect(lookups).toBe(1)
  await page.goto('/employee/transactions')
  await expect(page.getByRole('heading', { name: 'Access denied' })).toBeVisible()
  await page.goto('/employee/service?branch=8e8e293e-8aaa-4c5c-b332-f556ebc9e7f7')
  await expect(page.locator('input[name=loyalty_code]')).toHaveCount(0)
})

test('employee tables show customer balances, linked names and receipt references in details', async ({
  page,
}) => {
  const identity = fixtureIdentity('EMPLOYEE')
  await workspaceFixture(page, 'EMPLOYEE', 'en', ['customers.view', 'loyalty.transactions.view'])
  const id = 'b84ad03d-83be-4bd6-9ec1-8141ba7952b7'
  const ref = 'b284a80f-3da1-4c6e-bf4f-b8b5528414da'
  const date = '2026-12-28T09:00:00Z'
  const customer = {
    id,
    full_name: 'Voucher Customer',
    phone: '+12025550134',
    points_balance: 163,
    voucher_balance: { amount: '6', currency: 'ILS', branch_id: identity.branch_id },
    is_active: true,
    registration_branch_id: identity.branch_id,
    branch_name: 'Counter',
    created_at: date,
  }
  const paged = (items: unknown[]) => ({
    items,
    total: items.length,
    total_pages: 1,
    page: 1,
    page_size: 20,
  })
  await page.route(
    (url) => url.pathname === '/api/v1/my/customers',
    (route) => route.fulfill({ json: paged([customer]) }),
  )
  await page.route(
    (url) => url.pathname === `/api/v1/my/customers/${id}`,
    (route) => route.fulfill({ json: customer }),
  )
  await page.route(
    (url) => url.pathname === '/api/v1/my/loyalty/transactions',
    (route) => {
      expect(new URL(route.request().url()).searchParams.get('include_customer_names')).toBe('true')
      return route.fulfill({
        json: paged([
          {
            id: ref,
            customer_id: id,
            customer_name: customer.full_name,
            branch_id: identity.branch_id,
            created_at: date,
            points_delta: 163,
            balance_before: 0,
            balance_after: 163,
            transaction_type: 'EARN',
            program_type: 'POINTS',
            currency: 'ILS',
            allocations: [],
          },
        ]),
      })
    },
  )
  await page.goto('/employee/customers?search=Voucher')
  const name = page.getByRole('link', { name: customer.full_name })
  await expect(name).toBeVisible()
  await expect(page.getByText('163', { exact: true })).toBeVisible()
  await expect(page.getByText(/Available shopping voucher/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'View customer' })).toHaveAttribute(
    'href',
    new RegExp(id),
  )
  await name.click()
  await expect(page.getByRole('heading', { name: customer.full_name })).toBeVisible()
  await page.getByRole('link', { name: 'Back to customers' }).click()
  await expect(page).toHaveURL(/search=Voucher/)
  await page.goto('/employee/transactions')
  await expect(page.getByRole('cell', { name: customer.full_name })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Reference' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Details' }).click()
  await expect(page.getByRole('dialog')).toContainText(ref)
})

test('employee customer details fit while the workspace switches to the mobile drawer', async ({
  page,
}) => {
  await workspaceFixture(page, 'EMPLOYEE', 'ar', ['customers.view', 'customers.update'])
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.addInitScript(() => {
    const matchMedia = window.matchMedia.bind(window)
    window.matchMedia = (query) => {
      const media = matchMedia(query)
      // Keep the desktop snapshot until CSS has laid out the narrow viewport.
      if (query === '(min-width: 64rem)' && document.documentElement.dataset.testHoldDesktop) {
        Object.defineProperty(media, 'matches', { value: true })
      }
      return media
    }
  })
  const path = `/employee/customers/${phaseTwoDetail.id}`
  await page.route(`**/api/v1/my/customers/${phaseTwoDetail.id}?*`, (route) =>
    route.fulfill({
      json: { ...phaseTwoDetail, proximity: { enabled: false, apple_update: 'queued' } },
    }),
  )
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(path)
  const control = page.getByRole('switch')
  await expect(control).toBeEnabled()
  await expect(page.locator('.workspace-shell')).toHaveAttribute('data-desktop', 'true')
  await page.evaluate(() => {
    document.documentElement.dataset.testHoldDesktop = 'true'
  })
  await page.setViewportSize({ width: 320, height: 430 })
  await expect(page.locator('.workspace-shell')).toHaveAttribute('data-desktop', 'true')
  await expect(page.locator('.workspace-shell > .workspace-sidebar')).toBeHidden()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await expect(control).toBeEnabled()
  await page.reload()
  await expect(page.locator('.workspace-shell')).toHaveAttribute('data-desktop', 'false')
  await expect(control).not.toBeChecked()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

for (const role of ['MERCHANT_OWNER', 'EMPLOYEE'] as const) {
  test(`${role} transaction search combines names and references in the URL and resets paging`, async ({
    page,
  }) => {
    await workspaceFixture(page, role, 'en', ['loyalty.transactions.view'])
    if (role === 'MERCHANT_OWNER') {
      await page.route(
        (url) => url.pathname === '/api/v1/my/subscription/branches',
        (route) => route.fulfill({ json: fixturePage(ownerBranches) }),
      )
    }
    const path = `${workspaceBase[role]}/transactions`
    const baseParams = new URLSearchParams({
      ...(role === 'MERCHANT_OWNER' && { branch: east, actor: 'Fixture' }),
      page: '2',
      page_size: '10',
      date_from: '2026-12-01',
      date_to: '2026-12-31',
      sort_by: 'points_delta',
      sort_direction: 'asc',
    })
    const requests: URLSearchParams[] = []
    await page.route(
      (url) => url.pathname === '/api/v1/my/loyalty/transactions',
      (route) => {
        const params = new URL(route.request().url()).searchParams
        requests.push(params)
        const customer = params.get('customer_search')
        const reference = params.get('search')
        const match =
          (!customer || 'loyalty member'.includes(customer.toLowerCase())) &&
          (!reference || phaseTwoTransaction.id.startsWith(reference))
        const items = match
          ? [
              customer || reference
                ? phaseTwoTransaction
                : {
                    ...phaseTwoTransaction,
                    customer_name: 'Different customer',
                  },
            ]
          : []
        return route.fulfill({
          json: {
            ...fixturePage(items, 10),
            page: Number(params.get('page')),
            ...(match && !customer && !reference && { total: 21, total_pages: 3 }),
          },
        })
      },
    )
    await page.goto(`${path}?${baseParams}`)
    await expect(page.getByRole('cell', { name: 'Different customer' })).toBeVisible()
    expect(requests.at(-1)?.get('page')).toBe('2')
    const search = page.getByRole('searchbox', { name: 'Search by customer name' })
    await search.fill('loyalty mem')
    await expect(page.getByRole('cell', { name: 'Loyalty Member' })).toBeVisible()
    const nameRequest = requests.at(-1)
    expect(nameRequest?.get('page')).toBe('1')
    expect(nameRequest?.get('customer_search')).toBe('loyalty mem')
    expect(nameRequest?.get('branch_id')).toBe(
      role === 'MERCHANT_OWNER' ? east : fixtureIdentity('EMPLOYEE').branch_id,
    )
    expect(nameRequest?.get('actor_search')).toBe(role === 'MERCHANT_OWNER' ? 'Fixture' : null)
    expect(nameRequest?.get('date_from')).toBe('2026-12-01')
    expect(nameRequest?.get('sort_by')).toBe('points_delta')

    const advanced = page.getByRole('button', { name: /Advanced filters/i })
    const dialog = page.getByRole('dialog')
    const reference = dialog.getByLabel('Search by transaction reference')
    await expect(page.getByLabel('Search by transaction reference')).toHaveCount(0)
    await advanced.click()
    await expect(dialog.getByLabel('Search staff name or username')).toHaveCount(
      role === 'EMPLOYEE' ? 0 : 1,
    )
    await reference.fill('3a9e')
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(page).not.toHaveURL(/search=3a9e/)
    await advanced.click()
    await expect(reference).toHaveValue('')
    await reference.fill('3a9e')
    await dialog.getByRole('button', { name: 'Apply filters' }).click()
    await expect(page).toHaveURL(/search=3a9e/)
    await expect.poll(() => requests.at(-1)?.get('search')).toBe('3a9e')
    expect(requests.at(-1)?.get('customer_search')).toBe('loyalty mem')

    await page.reload()
    await expect(search).toHaveValue('loyalty mem')
    await advanced.click()
    await expect(reference).toHaveValue('3a9e')
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await page.goBack()
    await expect(search).toHaveValue('loyalty mem')
    await expect(page).not.toHaveURL(/search=3a9e/)
    await page.goForward()
    await expect(search).toHaveValue('loyalty mem')
    await expect(page).toHaveURL(/search=3a9e/)

    await page.getByRole('button', { name: /details/i }).click()
    await expect(dialog).toContainText(phaseTwoTransaction.id)
    await dialog.getByRole('button', { name: 'Close' }).click()
    await search.fill('no matching name')
    await expect(page.getByText('No matching results', { exact: false })).toBeVisible()
    await page.getByRole('button', { name: 'Reset filters' }).click()
    await expect(search).toHaveValue('')
    await expect.poll(() => requests.at(-1)?.has('search')).toBe(false)
    expect(requests.at(-1)?.has('customer_search')).toBe(false)
    if (role === 'MERCHANT_OWNER') await expect(page).toHaveURL(new RegExp(`branch=${east}`))
  })
}

for (const role of ['SUPER_ADMIN', 'MERCHANT_OWNER', 'EMPLOYEE'] as const) {
  test(`${role} search text has room for the icon in Arabic and English`, async ({ page }) => {
    await workspaceFixture(page, role, 'ar', ['customers.view'])
    await page.emulateMedia({ colorScheme: 'dark' })
    const admin = role === 'SUPER_ADMIN'
    if (role === 'MERCHANT_OWNER') {
      await page.route('**/api/v1/analytics/merchant/customers?*', (route) =>
        route.fulfill({ json: phaseTwoCustomerReport }),
      )
      await page.route('**/api/v1/analytics/merchant/loyalty?*', (route) =>
        route.fulfill({ json: phaseTwoLoyaltyReport }),
      )
    }
    await page.route(
      (url) => url.pathname === (admin ? '/api/v1/merchants' : '/api/v1/my/customers'),
      (route) => route.fulfill({ json: fixturePage([]) }),
    )
    await page.setViewportSize({ width: 320, height: 430 })
    await page.goto(`${workspaceBase[role]}/${admin ? 'merchants' : 'customers'}`)
    const field = page.getByRole('main').getByRole('searchbox')
    for (const dir of ['rtl', 'ltr']) {
      if (dir === 'ltr') {
        await page.getByRole('button', { name: 'English' }).click()
        await page.getByRole('button', { name: 'Switch to light theme' }).click()
      }
      await expect(page.locator('html')).toHaveAttribute('dir', dir)
      for (const query of ['', '1234567890', 'أسواق الأرز', 'Cedar 123 أرز '.repeat(8)]) {
        await field.fill(query)
        await expect(field).toHaveValue(query)
        const gap = await field.evaluate((element: HTMLInputElement) => {
          const input = element.getBoundingClientRect()
          const icon = element.parentElement?.querySelector('svg')?.getBoundingClientRect()
          if (!icon) return -1
          const { direction, paddingInlineStart } = getComputedStyle(element)
          const inset = parseFloat(paddingInlineStart)
          return direction === 'rtl'
            ? icon.left - (input.right - inset)
            : input.left + inset - icon.right
        })
        expect(gap).toBeGreaterThanOrEqual(4)
      }
      await field.press('ControlOrMeta+A')
      await field.press('Backspace')
      await expect(field).toBeFocused()
      await expect(field).toHaveValue('')
      for (const width of [320, 375, 390, 768, 1024, 1440, 1920]) {
        await page.setViewportSize({ width, height: width < 768 ? 430 : 830 })
        await expect(field).toBeVisible()
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
          width,
        )
      }
      await page.setViewportSize({ width: 320, height: 430 })
    }
  })
}
