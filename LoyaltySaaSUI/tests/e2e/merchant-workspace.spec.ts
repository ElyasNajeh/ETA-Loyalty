import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'
import { fixtureIdentity, problem } from '../fixtures/auth'
import {
  east,
  fixturePage,
  ownerBranches,
  ownerDashboard,
  ownerEntitlement,
  phaseTwoCustomer,
  phaseTwoCustomerReport,
  phaseTwoDetail,
  phaseTwoLoyaltyReport,
  phaseThreeDesign,
  phaseThreeReward,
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
      const key = `loyaltysaas.preferences.v1.account.${id}`
      if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify({ language, theme }))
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
  const tabs = page.getByRole('navigation', { name: 'Dashboard' })
  const purchases = tabs.getByRole('link', { name: 'Purchases and transactions' })
  await purchases.click()
  await expect(purchases).toHaveAttribute('aria-current', 'page')
  await page.reload()
  await expect(purchases).toHaveAttribute('aria-current', 'page')
  await expect(page.getByLabel('Reporting period')).toHaveValue('THIS_YEAR')
  await expect(page).toHaveURL(new RegExp(`branch=${east}`))
  await tabs.getByRole('link', { name: 'Branches and subscriptions' }).click()
  await expect(
    page.getByRole('region', { name: 'Subscription alerts' }).getByText('East branch'),
  ).toBeVisible()
  await page.goBack()
  await expect(purchases).toHaveAttribute('aria-current', 'page')
  await page.goForward()
  await expect(tabs.getByRole('link', { name: 'Branches and subscriptions' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  const nav = page.getByRole('navigation', { name: 'Workspace navigation' })
  await expect(nav.getByRole('link', { name: 'Analytics', exact: true })).toBeVisible()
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
  test(`owner approach locations at ${width}px in ${language} ${theme}`, async ({ page }) => {
    await workspace(page, language, theme)
    await page.setViewportSize({ width, height: 850 })
    const branch = {
      id: east,
      latitude: 31.53,
      longitude: 35.12,
      apple_proximity_enabled: true,
      google_proximity_enabled: true,
      proximity_radius: 1000,
      approach_locations: [],
    }
    await page.route('**/api/v1/my/merchant/proximity', (route) =>
      route.fulfill({
        json: { apple: { eligible_locations: 10 }, google: { eligible_locations: 10 } },
      }),
    )
    await page.route(`**/api/v1/my/branches/${east}`, (route) => route.fulfill({ json: branch }))
    await page.goto(`/merchant/card?branch=${east}&tab=proximity`)
    const add = page.getByRole('button', {
      name: language === 'ar' ? 'إضافة موقع' : 'Add location',
      exact: true,
    })
    await expect(add).toBeEnabled()
    const second = page.getByRole('group', { name: /2 · (Approach location|نقطة اقتراب)/ })
    await second.getByRole('textbox').first().fill('31.531')
    await second.getByRole('textbox').last().fill('35.12')
    await add.press('Enter')
    const remove = page.getByRole('button', { name: /Remove location 3|إزالة الموقع 3/ })
    await expect(remove).toBeVisible()
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width)
    if (width === 320 || width === 1440) {
      const result = await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
        .analyze()
      expect(result.violations).toEqual([])
    }
    await remove.click()
    await expect(second.getByRole('textbox').first()).toHaveValue('31.531')
    await expect(page.locator('input[name=proximity_radius]')).toHaveValue('1000')
  })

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

test('customer details, registration QR and settings fit in both directions', async ({ page }) => {
  await workspace(page, 'ar', 'dark')
  await page.route('**/api/v1/my/customers?*', (route) =>
    route.fulfill({ json: fixturePage([phaseTwoCustomer]) }),
  )
  await page.route(`**/api/v1/my/customers/${phaseTwoCustomer.id}?*`, (route) =>
    route.fulfill({ json: { ...phaseTwoDetail, date_of_birth: '2000-02-29' } }),
  )
  await page.route('**/api/v1/analytics/merchant/customers?*', (route) =>
    route.fulfill({ json: phaseTwoCustomerReport }),
  )
  await page.route('**/api/v1/analytics/merchant/loyalty?*', (route) =>
    route.fulfill({ json: phaseTwoLoyaltyReport }),
  )
  await page.route(`**/api/v1/my/branches/${east}/registration`, (route) =>
    route.fulfill({
      json: {
        url: `https://example.test/enroll/${'a'.repeat(32)}`,
        qr_code_data_uri:
          'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+VphcAAAAASUVORK5CYII=',
      },
    }),
  )
  await page.setViewportSize({ width: 320, height: 750 })
  await page.goto(`/merchant/customers?branch=${east}&search=Loyalty`)
  await expect(page.getByText('Loyalty Member', { exact: true })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  const violations = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
    .analyze()
  expect(violations.violations).toEqual([])
  await page.getByRole('button', { name: 'رمز التسجيل' }).click()
  const qr = page.getByRole('dialog')
  await expect(qr.getByRole('img', { name: 'رمز التسجيل' })).toBeVisible()
  await expect(qr.locator('[lang="ar"]')).toBeVisible()
  await expect(qr.locator('[lang="en"]')).toBeVisible()
  await qr.getByRole('button', { name: 'إغلاق' }).click()
  await page.getByRole('link', { name: 'عرض العميل' }).click()
  const birthday = page.getByText('تاريخ الميلاد', { exact: true })
  await expect(birthday).toBeVisible()
  await expect(birthday.locator('..').locator('dd')).toHaveText(
    new Intl.DateTimeFormat('ar-PS', { dateStyle: 'medium', timeZone: 'UTC' }).format(
      new Date('2000-02-29'),
    ),
  )
  await page.getByRole('link', { name: 'النقاط والأرصدة' }).click()
  await expect(page.getByText('الأرصدة حسب فرع الكسب')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Loyalty Member' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await page.setViewportSize({ width: 1024, height: 900 })
  await page.getByRole('button', { name: 'English' }).click()
  await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
  await page.getByRole('link', { name: 'Back to customers' }).click()
  await expect(page).toHaveURL(/search=Loyalty/)
  await page.goto('/merchant/account/appearance')
  await expect(page).toHaveURL(/\/merchant\/settings\?tab=appearance$/)
  await expect(
    page.getByRole('main').getByRole('navigation', { name: 'Settings' }).getByRole('link'),
  ).toHaveCount(3)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1024)
})

for (const [width, language, theme] of [
  [320, 'ar', 'dark'],
  [1440, 'en', 'light'],
] as const) {
  test(`rewards and card editing are accessible at ${width}px in ${language}`, async ({ page }) => {
    await workspace(page, language, theme)
    await page.setViewportSize({ width, height: 880 })
    await page.route(
      (url) => url.pathname === '/api/v1/my/rewards',
      (route) => route.fulfill({ json: fixturePage([phaseThreeReward]) }),
    )
    await page.route(
      (url) => url.pathname === '/api/v1/analytics/merchant/loyalty',
      (route) =>
        route.fulfill({
          json: { ...phaseTwoLoyaltyReport, reward_count: 1, active_reward_count: 1 },
        }),
    )
    await page.route(`**/api/v1/my/branches/${east}/card-design`, (route) =>
      route.fulfill({ json: phaseThreeDesign }),
    )
    await page.goto(`/merchant/rewards?branch=${east}`)
    await expect(
      page.getByText(language === 'ar' ? 'قهوة مجانية' : 'Free coffee', { exact: true }),
    ).toBeVisible()
    await page
      .getByRole('button', { name: language === 'ar' ? 'بطاقات' : 'Cards', exact: true })
      .click()
    await expect(page.getByRole('article')).toBeVisible()
    await expect(page).toHaveURL(/view=cards/)
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width)
    await page.goto(`/merchant/card?branch=${east}`)
    await expect(
      page.getByLabel(language === 'ar' ? 'عنوان البطاقة بالعربية' : 'Card title in Arabic'),
    ).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.locator('html')).toHaveAttribute('dir', language === 'ar' ? 'rtl' : 'ltr')
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width)
    const result = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
      .analyze()
    expect(result.violations).toEqual([])
  })
}

test('private browser card shows reward progress and does not offer self-redemption', async ({
  page,
}) => {
  await page.route('**/api/v1/auth/me', (route) =>
    route.fulfill({ status: 401, json: problem('AUTHENTICATION_REQUIRED') }),
  )
  await page.route('**/api/v1/auth/refresh', (route) =>
    route.fulfill({ status: 401, json: problem('AUTHENTICATION_REQUIRED') }),
  )
  await page.route('**/api/v1/public/customers/wallet-session', (route) =>
    route.fulfill({
      json: {
        merchant_slug: 'fixture-shop',
        merchant_name: 'Fixture Shop',
        points: '8',
        qr_code_data_uri: '',
        promotional_consent: false,
        appearance: {
          title: 'Coffee Club',
          background_color: '#1E3A5F',
          foreground_color: '#FFFFFF',
        },
      },
    }),
  )
  await page.route('**/api/v1/public/wallet/capabilities', (route) =>
    route.fulfill({ json: { apple_available: false, google_available: false } }),
  )
  await page.route(
    (url) => url.pathname === '/api/v1/public/customers/wallet-session/rewards',
    (route) =>
      route.fulfill({
        json: {
          redeemable_balance: 8,
          rewards: fixturePage([{ ...phaseThreeReward, eligible: false, remaining_points: 1 }]),
        },
      }),
  )
  await page.goto('/wallet')
  await page.getByRole('button', { name: 'English' }).click()
  await page.getByRole('button', { name: /continue to your card/i }).click()
  await expect(page.getByRole('heading', { name: 'Coffee Club' })).toBeVisible()
  await page.getByRole('button', { name: 'Available rewards', exact: true }).click()
  await expect(page.getByText('1 more point needed')).toBeVisible()
  await expect(page.getByRole('button', { name: /redeem/i })).toHaveCount(0)
})

test('birthday campaign reviews the backend audience and preserves a draft while delivery is disabled', async ({
  page,
}) => {
  await workspace(page)
  const campaignId = '321fa443-d8a8-42bc-9ade-333c781d77cb'
  const stamp = '2026-12-27T09:00:00Z'
  let saves = 0
  let attemptedDelivery = false
  await page.route('**/api/v1/my/marketing/policy', (route) =>
    route.fulfill({
      json: {
        marketing_enabled: true,
        google_wallet_enabled: false,
        google_delivery_blocker: 'GOOGLE_WALLET_DISABLED',
      },
    }),
  )
  await page.route('**/api/v1/my/marketing/audience/preview', (route) => {
    expect(route.request().postDataJSON()).toMatchObject({
      target_type: 'ALL_CUSTOMERS',
      audience_filters: { birthday: 'UPCOMING', upcoming_days: 7 },
    })
    return route.fulfill({
      json: {
        targeted_customers: 3,
        apple_registered_customers: 1,
        google_reported_saved_customers: 1,
        google_marketing_eligible_customers: 0,
        google_delivery_blocker: 'GOOGLE_WALLET_DISABLED',
      },
    })
  })
  await page.route('**/api/v1/my/marketing/campaigns', (route) => {
    expect(route.request().method()).toBe('POST')
    expect(route.request().postDataJSON()).toMatchObject({
      name: 'December birthday offer',
      audience_filters: { birthday: 'UPCOMING', upcoming_days: 7 },
    })
    saves++
    return route.fulfill({ status: 201, json: { id: campaignId } })
  })
  await page.route(`**/api/v1/my/marketing/campaigns/${campaignId}`, (route) =>
    route.fulfill({
      json: {
        id: campaignId,
        name: 'December birthday offer',
        title: 'Birthday offer',
        status: 'DRAFT',
        created_at: stamp,
        updated_at: stamp,
        target_type: 'ALL_CUSTOMERS',
        selected_customer_ids: [],
      },
    }),
  )
  await page.route(`**/api/v1/my/marketing/campaigns/${campaignId}/submit`, async (route) => {
    attemptedDelivery = true
    await route.abort()
  })
  await page.setViewportSize({ width: 320, height: 850 })
  await page.goto('/merchant/marketing/new')
  await page.getByLabel('Campaign name').fill('December birthday offer')
  await page.getByLabel('Title in Arabic').fill('عرض عيد الميلاد')
  await page.getByLabel('Title in English').fill('Birthday offer')
  await page.getByLabel('Message in Arabic').fill('عرض لأسبوع عيد الميلاد')
  await page.getByLabel('Message in English').fill('An offer for your birthday week')
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await page.getByLabel('Audience segment').selectOption('birthday')
  await page.getByLabel('Birthday period').selectOption('UPCOMING')
  await page.getByLabel('Number of days including today').fill('7')
  await page.getByRole('button', { name: 'Estimate audience' }).click()
  await expect(page.getByText('Eligible for Google notifications')).toBeVisible()
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Confirm delivery' })).toBeDisabled()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  expect(
    (await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze())
      .violations,
  ).toEqual([])
  await page.getByRole('button', { name: 'Save draft' }).click()
  await expect(page.getByRole('heading', { name: 'December birthday offer' })).toBeVisible()
  expect(saves).toBe(1)
  expect(attemptedDelivery).toBe(false)
})

test('Arabic notification history separates provider acceptance from device delivery and quota limits', async ({
  page,
}) => {
  await workspace(page, 'ar', 'dark')
  await page.setViewportSize({ width: 320, height: 720 })
  await page.route('**/api/v1/my/marketing/policy', (route) =>
    route.fulfill({
      json: {
        marketing_enabled: true,
        apple_balance_notifications: true,
        google_balance_notifications: true,
      },
    }),
  )
  await page.route('**/api/v1/analytics/merchant/marketing*', (route) =>
    route.fulfill({
      json: {
        total_campaigns: 1,
        distinct_targeted_customers: 1,
        statuses: { COMPLETED: 1 },
        google: { accepted: 0, failed: 0, skipped: 1, pending: 0 },
        apple: { accepted: 1, failed: 0, skipped: 0, pending: 0 },
      },
    }),
  )
  const stamp = '2026-12-27T09:00:00Z'
  const base = {
    campaign_id: east,
    customer_id: phaseTwoCustomer.id,
    branch_id: east,
    name: 'عرض',
    title: 'مكافأة',
    title_ar: null,
    title_en: null,
    updated_at: stamp,
    attempt_count: 0,
  }
  await page.route('**/api/v1/my/marketing/notifications*', (route) =>
    route.fulfill({
      json: fixturePage([
        {
          ...base,
          provider: 'GOOGLE',
          status: 'SKIPPED',
          reason: 'GOOGLE_NOTIFICATION_QUOTA',
          accepted_at: null,
        },
        { ...base, provider: 'APPLE', status: 'ACCEPTED', reason: null, accepted_at: stamp },
      ]),
    }),
  )
  await page.goto('/merchant/marketing?tab=notifications')
  await expect(page.getByText(/لا يؤكد أي منهما/)).toBeVisible()
  await expect(page.getByText(/حد التنبيهات خلال/)).toBeVisible()
  await expect(page.getByRole('img', { name: 'تُسجَّل المحاولات لكل تحديث للبطاقة' })).toBeAttached()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  expect(
    (await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze())
      .violations,
  ).toEqual([])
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
  test(`reactivation settings fit ${width}px in ${language} ${theme}`, async ({ page }) => {
    await workspace(page, language, theme)
    await page.setViewportSize({ width, height: 900 })
    await page.route('**/api/v1/my/marketing/reactivation', (route) =>
      route.fulfill({ json: null }),
    )
    await page.route('**/api/v1/my/marketing/policy', (route) =>
      route.fulfill({ json: { marketing_enabled: true } }),
    )
    await page.goto('/merchant/marketing?tab=reactivation')
    const tab = page.getByRole('link', {
      name: language === 'ar' ? 'استعادة العملاء' : 'Customer Reactivation',
    })
    await expect(tab).toHaveAttribute('aria-current', 'page')
    const toggle = page.getByRole('checkbox', {
      name:
        language === 'ar'
          ? 'تفعيل استعادة العملاء تلقائيًا'
          : 'Enable automatic customer reactivation',
    })
    await expect(toggle).not.toBeChecked()
    await toggle.focus()
    await toggle.press('Space')
    await expect(toggle).toBeChecked()
    await expect(page.locator('html')).toHaveAttribute('dir', language === 'ar' ? 'rtl' : 'ltr')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width)
    if (width === 320 || width === 1440) {
      expect(
        (await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze())
          .violations,
      ).toEqual([])
    }
  })
}

test('registration dialog scrolls in a short viewport and returns keyboard focus', async ({
  page,
}, info) => {
  await workspace(page)
  await page.setViewportSize({ width: 320, height: 360 })
  await page.goto(`/merchant?branch=${east}`)
  const open = page.getByRole('button', { name: 'Register customer', exact: true })
  await expect(open).toBeEnabled()
  await open.focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog', { name: 'Register customer' })
  await expect(dialog).toBeVisible()
  const phone = dialog.getByRole('textbox', { name: /phone/i })
  await phone.focus()
  await expect(phone).toBeFocused()
  await phone.fill('0599123456')
  const cancel = dialog.getByRole('button', { name: 'Cancel' })
  await cancel.focus()
  await expect(cancel).toBeInViewport()
  for (const viewport of [
    { width: 320, height: 360 },
    { width: 768, height: 360 },
  ]) {
    await page.setViewportSize(viewport)
    const size = await dialog.evaluate((element) => ({
      width: element.clientWidth,
      scrollWidth: element.scrollWidth,
      top: element.getBoundingClientRect().top,
      bottom: element.getBoundingClientRect().bottom,
    }))
    expect(size.scrollWidth).toBeLessThanOrEqual(size.width)
    expect(size.top).toBeGreaterThanOrEqual(0)
    expect(size.bottom).toBeLessThanOrEqual(viewport.height)
    const path = info.outputPath(`registration-${viewport.width}x${viewport.height}.png`)
    await page.screenshot({ path })
    await info.attach('registration dialog', { path, contentType: 'image/png' })
  }
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(open).toBeFocused()
})

test('quick service offers one branch prompt when none is selected', async ({ page }) => {
  await workspace(page)
  await page.setViewportSize({ width: 320, height: 430 })
  await page.goto('/merchant/service')
  const messages = page.getByText('Select a branch in the header to continue.', { exact: true })
  await expect(messages).toHaveCount(1)
  await messages.click()
  await expect(page.getByRole('main').getByRole('button', { name: /East branch/i })).toBeVisible()
})

test('customer proximity stays accessible in both directions and saves via keyboard', async ({
  page,
}) => {
  await workspace(page, 'ar', 'dark')
  const path = `/my/customers/${phaseTwoCustomer.id}`
  let enabled = true
  await page.route(`**/api/v1${path}?*`, (route) =>
    route.fulfill({ json: { ...phaseTwoDetail, proximity: { enabled, apple_update: 'idle' } } }),
  )
  await page.route(`**/api/v1${path}/proximity`, (route) => {
    expect(route.request().method()).toBe('PUT')
    enabled = route.request().postDataJSON().enabled === true
    return route.fulfill({ json: { enabled, apple_update: 'queued' } })
  })
  await page.setViewportSize({ width: 320, height: 820 })
  await page.goto(`/merchant/customers/${phaseTwoCustomer.id}`)
  const control = page.getByRole('switch')
  const toast = page.locator('[data-sonner-toast]')
  const audit = async () => {
    const result = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
      .analyze()
    expect(result.violations).toEqual([])
  }
  const auditSavedToast = async (label: string) => {
    await expect(toast).toHaveText(label)
    // Hover pauses Sonner's auto-dismiss. Audit its rendered colors after the entrance fade.
    await toast.hover()
    await expect(toast).toHaveCSS('opacity', '1')
    await audit()
  }
  await expect(control).toBeChecked()
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await control.focus()
  await control.press('Space')
  await expect(control).not.toBeChecked()
  for (const language of ['ar', 'en']) {
    if (language === 'en') {
      await page.getByRole('button', { name: 'English' }).click()
      await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
      await expect(page.getByRole('switch', { name: 'Proximity Notifications' })).toBeVisible()
      await page.getByRole('button', { name: 'Switch to light theme' }).click()
    }
    for (const width of [320, 375, 390, 768, 1024, 1440, 1920]) {
      await page.setViewportSize({ width, height: 820 })
      await expect(control).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width,
      )
      if (width === 320) {
        if (language === 'ar') {
          await auditSavedToast('تم حفظ تفضيل إشعارات القرب.')
        } else {
          await expect(toast).toHaveCount(0)
          await audit()
        }
      }
    }
  }
  await page.setViewportSize({ width: 320, height: 820 })
  await page.reload()
  await expect(control).not.toBeChecked()
  await control.focus()
  await control.press('Enter')
  await expect(control).toBeChecked()
  await auditSavedToast('Proximity preference saved.')
})
