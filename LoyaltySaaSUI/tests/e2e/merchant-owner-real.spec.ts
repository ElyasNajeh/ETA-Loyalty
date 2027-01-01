import { expect, test } from '@playwright/test'
import jsQR from 'jsqr'
import type { components } from '../../src/lib/api/generated'

test('real owner registers, earns and redeems in an explicitly selected branch', async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(90_000)
  const login = await page.request.post('/api/v1/auth/login', {
    headers: { Origin: baseURL ?? 'http://localhost:5173' },
    data: { username: 'authfixture-active-owner', password: 'Task 02 disposable password!' },
  })
  expect(login.status()).toBe(200)
  const owner: components['schemas']['IdentityResponse'] = await login.json()
  await page.addInitScript((id) => {
    localStorage.setItem(
      `loyaltysaas.preferences.v1.account.${id}`,
      JSON.stringify({ language: 'en' }),
    )
  }, owner.id)
  const branches = await page.request.get('/api/v1/my/subscription/branches')
  expect(branches.status()).toBe(200)
  const { items }: components['schemas']['PaginatedResponse_OwnerBranchSubscription_'] =
    await branches.json()
  const branch = items.find((row) => row.status === 'TRIAL' && row.is_active)
  expect(branch).toBeDefined()
  await page.goto(`/merchant?branch=${branch?.branch_id}`)
  const register = page.getByRole('button', { name: 'Register customer', exact: true })
  await expect(register).toBeEnabled()
  await register.click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Full name').fill('Phase One Test Customer')
  await dialog.getByLabel(/Phone/).fill('+12025550183')
  await dialog.getByLabel('Date of birth').fill('1996-02-29')
  const registration = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && response.url().endsWith('/my/customers'),
  )
  await dialog.getByRole('button', { name: 'Register customer', exact: true }).click()
  const result = await registration
  expect(result.status()).toBe(201)
  const created: components['schemas']['CustomerResponse'] = await result.json()
  const customer = await page.request.get(`/api/v1/my/customers/${created.id}`)
  const details: components['schemas']['CustomerDetail'] = await customer.json()
  expect(details.loyalty_code).toMatch(/^[a-f0-9]{32}$/)
  await expect(dialog).toHaveCount(0)

  const reward = await page.request.post('/api/v1/my/rewards', {
    headers: { Origin: baseURL ?? 'http://localhost:5173' },
    data: {
      name_ar: 'مكافأة الاختبار',
      name_en: 'Phase One Test Reward',
      reward_type: 'FREE_ITEM',
      points_required: 5,
    },
  })
  expect(reward.status()).toBe(201)
  await page.getByRole('button', { name: 'Scan customer card', exact: true }).click()
  await dialog.getByLabel('Customer card code').fill(details.loyalty_code ?? '')
  await dialog.getByRole('button', { name: 'Find customer' }).click()
  await expect(dialog.getByText('Phase One Test Customer')).toBeVisible()
  await dialog.getByRole('button', { name: 'Earn points' }).click()
  await dialog.getByLabel(/Purchase amount/).fill('100')
  await dialog.getByRole('button', { name: 'Preview' }).click()
  await expect(dialog.getByText(/Points to earn/)).toBeVisible()
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(dialog).toHaveCount(0)

  await page.getByRole('button', { name: 'Redeem points' }).click()
  await dialog.getByLabel('Customer card code').fill(details.loyalty_code ?? '')
  await dialog.getByRole('button', { name: 'Find customer' }).click()
  await dialog.getByRole('button', { name: /Phase One Test Reward/ }).click()
  await expect(dialog.getByText(/Balance after confirmation/)).toBeVisible()
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(dialog).toHaveCount(0)
  const refreshed = await page.request.get(
    `/api/v1/analytics/merchant/dashboard?branch_id=${branch?.branch_id}`,
  )
  expect(refreshed.status()).toBe(200)
  const summary: components['schemas']['MerchantDashboard'] = await refreshed.json()
  expect(
    summary.recent_transactions
      .filter((row) => row.customer_name === 'Phase One Test Customer')
      .map((row) => row.transaction_type),
  ).toEqual(['REDEEM', 'EARN'])

  await page.goto(`/merchant/transactions?branch=${branch?.branch_id}`)
  await page.getByRole('searchbox', { name: 'Search by customer name' }).fill('one test')
  await expect(page.getByRole('link', { name: 'Phase One Test Customer' })).toHaveCount(2)
  await expect(page).toHaveURL(/customer=one\+test/)

  await page.goto(`/merchant/customers?branch=${branch?.branch_id}&search=Phase%20One`)
  await expect(page.getByText('Phase One Test Customer', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Registration QR', exact: true }).click()
  const qr = page.getByRole('dialog')
  const qrImage = qr.getByRole('img', { name: 'Registration QR' })
  await expect(qrImage).toBeVisible()
  const pixels = await qrImage.evaluate(async (image: HTMLImageElement) => {
    await image.decode()
    const canvas = document.createElement('canvas')
    canvas.width = image.naturalWidth
    canvas.height = image.naturalHeight
    const context = canvas.getContext('2d')
    if (!context) throw new Error('Canvas unavailable')
    context.drawImage(image, 0, 0)
    return {
      width: canvas.width,
      height: canvas.height,
      data: Array.from(context.getImageData(0, 0, canvas.width, canvas.height).data),
    }
  })
  const decoded = jsQR(new Uint8ClampedArray(pixels.data), pixels.width, pixels.height)
  const registrationLink = await (
    await page.request.get(`/api/v1/my/branches/${branch?.branch_id}/registration`)
  ).json()
  expect(decoded?.data).toBe(registrationLink.url)
  await page.emulateMedia({ media: 'print' })
  await expect(page.locator('.qr-print img[alt="Registration QR"]')).toBeVisible()
  await page.emulateMedia({ media: 'screen' })
  const enrolled = await page.request.get(
    `/api/v1/public/customers${new URL(registrationLink.url).pathname}`,
  )
  expect(enrolled.status()).toBe(200)
  await qr.getByRole('button', { name: 'Close', exact: true }).click()

  await page.getByRole('link', { name: 'View customer', exact: true }).click()
  const customerTabs = page.getByRole('navigation', { name: 'View customer' })
  await customerTabs.getByRole('link', { name: 'Transactions', exact: true }).click()
  await expect(page.getByRole('cell', { name: 'Redeemed points', exact: true })).toBeVisible()
  await customerTabs.getByRole('link', { name: 'Loyalty Card', exact: true }).click()
  await expect(page.getByText('No card record', { exact: true })).toHaveCount(2)
  await page.getByRole('button', { name: 'Recover card access' }).click()
  const recovery = page.getByRole('dialog')
  await expect(recovery.getByRole('button', { name: 'Create one-time link' })).toBeDisabled()
  await recovery.getByRole('checkbox').check()
  const issued = page.waitForResponse(
    (response) =>
      response.url().endsWith('/recovery-links') && response.request().method() === 'POST',
  )
  await recovery.getByRole('button', { name: 'Create one-time link' }).click()
  expect((await issued).status()).toBe(201)
  await expect(recovery.getByText(/link can be used once/)).toBeVisible()
  await recovery.getByRole('button', { name: 'Close', exact: true }).click()
  await page.getByRole('link', { name: 'Back to customers' }).click()
  await expect(page).toHaveURL(/search=Phase\+One/)
  await page.goto(`/merchant/analytics?branch=${branch?.branch_id}&preset=TODAY`)
  await expect(page.getByRole('heading', { name: 'Branch performance' })).toBeVisible()
  await expect(page.getByText('Earning transactions', { exact: true }).first()).toBeVisible()

  // Continue in the same disposable tenant so the new rules are checked against real historical activity.
  await page.goto(`/merchant/loyalty?branch=${branch?.branch_id}&tab=earning`)
  await page.getByLabel('Earning method').selectOption('QUANTITY_BASED')
  await page.getByLabel('Points per rule').fill('1')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText(/Loyalty settings saved/)).toBeVisible()

  await page.goto(`/merchant/rewards/new?branch=${branch?.branch_id}&view=cards&search=Coffee`)
  await page.getByLabel('Name in Arabic').fill('قهوة تجريبية')
  await page.getByLabel('Name in English').fill('Coffee Reward')
  await page.getByLabel('Required points').fill('9')
  await page.getByRole('button', { name: 'Save changes' }).click()
  const replacement = page.getByRole('alertdialog', { name: 'Replace active reward' })
  await expect(replacement.getByText(/Phase One Test Reward/)).toBeVisible()
  await replacement.getByRole('button', { name: 'Replace active reward' }).click()
  await expect(page).toHaveURL(/\/merchant\/rewards\?/u)
  await expect(page.getByRole('heading', { name: 'Coffee Reward' })).toBeVisible()

  await page.goto(`/merchant/card?branch=${branch?.branch_id}`)
  await page.getByLabel('Card title in Arabic').fill('بطاقة القهوة')
  await page.getByLabel('Card title in English').fill('Coffee Card')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText(/Branch card design saved/)).toBeVisible()
  await page.getByRole('link', { name: 'Apple Wallet' }).click()
  await expect(page.getByText('Wallet service currently unavailable')).toBeVisible()

  const proofContext = await browser.newContext({ baseURL, ignoreHTTPSErrors: true })
  try {
    const customerPage = await proofContext.newPage()
    const privateRewards = '/api/v1/public/customers/wallet-session/rewards'
    expect((await customerPage.request.get(privateRewards)).status()).toBe(401)
    const publicEnrollment = `/api/v1/public/customers${new URL(registrationLink.url).pathname}`
    expect(
      (
        await customerPage.request.post(publicEnrollment, {
          headers: { Origin: baseURL ?? 'http://localhost:5173' },
          data: { full_name: 'Coffee Fixture', phone: '+12025550188', date_of_birth: '1996-02-29' },
        })
      ).status(),
    ).toBe(202)
    await customerPage.goto('/wallet')
    await customerPage.getByRole('button', { name: 'English' }).click()
    await customerPage.getByRole('button', { name: 'Continue to your card' }).click()
    await expect(customerPage.getByRole('heading', { name: 'Coffee Card' })).toBeVisible()
    await customerPage.getByRole('button', { name: 'Available rewards', exact: true }).click()
    const catalog = customerPage.getByRole('article').filter({ hasText: 'Coffee Reward' })
    await expect(catalog.getByText('9 more points needed')).toBeVisible()

    const lookup = await page.request.get('/api/v1/my/customers?search=Coffee%20Fixture')
    expect(lookup.status()).toBe(200)
    const customer = (await lookup.json()).items[0]
    expect(customer.date_of_birth).toBeUndefined()
    const details = await page.request.get(
      `/api/v1/my/customers/${customer.id}?include_history=false`,
    )
    expect(details.status()).toBe(200)
    expect((await details.json()).date_of_birth).toBe('1996-02-29')
    const earnedInput = {
      customer_id: customer.id,
      branch_id: branch?.branch_id,
      purchase_quantity: 9,
    }
    const headers = { Origin: baseURL ?? 'http://localhost:5173' }
    const preview = await page.request.post('/api/v1/my/loyalty/earn/preview', {
      headers,
      data: earnedInput,
    })
    expect(preview.status()).toBe(200)
    const calculated = await preview.json()
    expect(calculated.calculated_points).toBe(9)
    const earning = await page.request.post('/api/v1/my/loyalty/transactions', {
      headers,
      data: {
        ...earnedInput,
        idempotency_key: crypto.randomUUID(),
        settings_version: calculated.settings_version,
        expected_balance_before: calculated.balance_before,
      },
    })
    expect(earning.status()).toBe(201)
    expect((await earning.json()).purchase_quantity).toBe(9)
    await customerPage.reload()
    await customerPage.getByRole('button', { name: 'Continue to your card' }).click()
    await customerPage.getByRole('button', { name: 'Available rewards', exact: true }).click()
    await expect(catalog.getByText('Enough points to redeem')).toBeVisible()
  } finally {
    await proofContext.close()
  }
  await page.goto(`/merchant/analytics?branch=${branch?.branch_id}&preset=TODAY&tab=rewards`)
  await expect(page.getByRole('heading', { name: 'Most redeemed rewards' })).toBeVisible()
  await expect(page.getByText('Phase One Test Reward', { exact: true })).toBeVisible()
})

test('real employee quick service registers, earns and redeems at its assigned branch', async ({
  page,
  browser,
  baseURL,
}) => {
  const headers = { Origin: baseURL ?? 'http://localhost:5173' }
  const password = 'Task 02 disposable password!'
  const owner = await page.request.post('/api/v1/auth/login', {
    headers,
    data: { username: 'authfixture-quick-service-owner', password },
  })
  expect(owner.status()).toBe(200)
  const directory = await page.request.get(
    '/api/v1/my/employees?search=authfixture-quick-service-employee',
  )
  expect(directory.status()).toBe(200)
  const [employee] = (await directory.json()).items
  expect(employee).toBeDefined()
  const grants = await page.request.put(`/api/v1/my/employees/${employee.id}/permissions`, {
    headers,
    data: {
      permissions: [
        'customers.create',
        'customers.view',
        'customers.recover',
        'loyalty.earn',
        'loyalty.transactions.view',
        'rewards.redeem',
      ],
    },
  })
  expect(grants.status()).toBe(200)
  const settings = await page.request.patch('/api/v1/my/loyalty/settings', {
    headers,
    data: { earning_mode: 'VISIT_BASED', points_per_rule: 10, minimum_purchase_amount: '0' },
  })
  expect(settings.status()).toBe(200)
  const reward = await page.request.post('/api/v1/my/rewards', {
    headers,
    data: {
      name_ar: 'مكافأة الخدمة',
      name_en: 'Service fixture reward',
      reward_type: 'FREE_ITEM',
      points_required: 5,
    },
  })
  expect(reward.status()).toBe(201)
  const context = await browser.newContext({ baseURL, ignoreHTTPSErrors: true })
  try {
    const staff = await context.newPage()
    const login = await staff.request.post('/api/v1/auth/login', {
      headers,
      data: { username: 'authfixture-quick-service-employee', password },
    })
    expect(login.status()).toBe(200)
    const identity: components['schemas']['IdentityResponse'] = await login.json()
    expect(identity.branch_id).toBe(employee.branch_id)
    await staff.addInitScript(
      (id) =>
        localStorage.setItem(
          `loyaltysaas.preferences.v1.account.${id}`,
          JSON.stringify({ language: 'en' }),
        ),
      identity.id,
    )
    await staff.goto('/employee/service')
    await staff.getByRole('button', { name: 'Register customer', exact: true }).click()
    const dialog = staff.getByRole('dialog')
    await dialog.getByLabel('Full name').fill('Service fixture customer')
    await dialog.getByLabel(/Phone/).fill('+12025550197')
    const registration = staff.waitForResponse(
      (response) =>
        response.request().method() === 'POST' && response.url().endsWith('/my/customers'),
    )
    await dialog.getByRole('button', { name: 'Register customer', exact: true }).click()
    const registered = await registration
    expect(registered.status()).toBe(201)
    const customer: components['schemas']['CustomerResponse'] = await registered.json()
    expect(customer.registration_branch_id).toBe(identity.branch_id)
    await expect(dialog).toHaveCount(0)

    const saved = await staff.request.get(`/api/v1/my/customers/${customer.id}`)
    expect(saved.status()).toBe(200)
    const { loyalty_code }: components['schemas']['CustomerDetail'] = await saved.json()
    expect(loyalty_code).toMatch(/^[a-f0-9]{32}$/)
    await staff.getByLabel('Search name or phone').fill('Service fixture customer')
    await staff.getByRole('button', { name: 'Service fixture customer', exact: true }).click()
    await expect(staff.getByText(loyalty_code ?? '', { exact: true })).toBeVisible()
    await expect(staff.getByRole('button', { name: 'Copy customer card code' })).toBeEnabled()
    await staff.getByRole('button', { name: 'Scan next customer' }).click()
    await staff.getByLabel('Customer card code').fill(loyalty_code ?? '')
    await staff.getByRole('button', { name: 'Find customer', exact: true }).click()
    await expect(staff.getByRole('heading', { name: 'Service fixture customer' })).toBeVisible()
    await staff.getByRole('button', { name: 'Earn points', exact: true }).click()
    await dialog.getByRole('button', { name: 'Preview' }).click()
    await expect(dialog.getByText(/Points to earn/)).toContainText('10')
    await dialog.getByRole('button', { name: 'Confirm' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(staff.getByText(/Points available to redeem/)).toContainText('10')
    await expect(staff.getByText('Customer balance: 10 (Points)')).toBeVisible()

    await staff.getByRole('button', { name: 'Redeem points', exact: true }).click()
    await dialog.getByRole('button', { name: /Service fixture reward/ }).click()
    await dialog.getByRole('button', { name: 'Confirm' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(staff.getByText(/Points available to redeem/)).toContainText('5')
    const transactions = await staff.request.get(
      `/api/v1/my/loyalty/transactions?customer_id=${customer.id}`,
    )
    expect(transactions.status()).toBe(200)
    const history: components['schemas']['TransactionsPage'] = await transactions.json()
    expect(
      history.items.map((row) => [row.transaction_type, row.branch_id, row.actor_user_id]),
    ).toEqual([
      ['REDEEM', identity.branch_id, identity.id],
      ['EARN', identity.branch_id, identity.id],
    ])
    await staff.goto('/employee/transactions')
    await staff.getByRole('searchbox', { name: 'Search by customer name' }).fill('fixture cust')
    await expect(staff).toHaveURL(/customer=fixture\+cust/)
    await expect(staff.getByRole('cell', { name: 'Service fixture customer' })).toHaveCount(2)
    const reference = history.items[0]?.id.slice(0, 8)
    expect(reference).toBeDefined()
    await staff.getByRole('button', { name: 'Advanced filters' }).click()
    await dialog.getByLabel('Search by transaction reference').fill(reference ?? '')
    await dialog.getByRole('button', { name: 'Apply filters' }).click()
    await expect(staff.getByRole('cell', { name: 'Service fixture customer' })).toHaveCount(1)

    await staff.goto(`/employee/customers/${customer.id}?tab=card`)
    await staff.getByRole('button', { name: 'Recover card access' }).click()
    await expect(dialog.getByRole('button', { name: 'Create one-time link' })).toBeDisabled()
    await dialog.getByRole('checkbox').check()
    await dialog.getByRole('button', { name: 'Create one-time link' }).click()
    await expect(dialog.getByRole('textbox', { name: 'Private recovery link' })).toHaveAttribute(
      'readonly',
    )
  } finally {
    await context.close()
  }
})

test('real stamp program changes units, earns by eligible item, and preserves the balance after redemption', async ({
  page,
  baseURL,
}) => {
  const headers = { Origin: baseURL ?? 'http://localhost:5173' }
  const auth = await page.request.post('/api/v1/auth/login', {
    headers,
    data: { username: 'authfixture-stamps-owner', password: 'Task 02 disposable password!' },
  })
  expect(auth.status()).toBe(200)
  const owner: components['schemas']['IdentityResponse'] = await auth.json()
  await page.addInitScript(
    (id) =>
      localStorage.setItem(
        `loyaltysaas.preferences.v1.account.${id}`,
        JSON.stringify({ language: 'en' }),
      ),
    owner.id,
  )
  const branches = await page.request.get('/api/v1/my/subscription/branches')
  expect(branches.status()).toBe(200)
  const { items } =
    (await branches.json()) as components['schemas']['PaginatedResponse_OwnerBranchSubscription_']
  const [branch] = items
  if (!branch) throw new Error('The stamp test fixture has no covered branch')
  const branchId = branch.branch_id
  await page.goto(`/merchant/loyalty?branch=${branchId}`)
  await page.getByRole('button', { name: 'Switch to Stamps' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Active program: Stamps')).toBeVisible()
  const rules = await page.request.patch('/api/v1/my/loyalty/settings', {
    headers,
    data: { earning_mode: 'QUANTITY_BASED', points_per_rule: 1 },
  })
  expect(rules.status()).toBe(200)
  const product = await page.request.post('/api/v1/my/loyalty/products', {
    headers,
    data: { name_en: 'Espresso', name_ar: 'إسبريسو', branch_id: branchId },
  })
  expect(product.status()).toBe(201)
  const member = await page.request.post('/api/v1/my/customers', {
    headers,
    data: {
      full_name: 'Stamp fixture customer',
      phone: '+12025550169',
      registration_branch_id: branchId,
    },
  })
  expect(member.status()).toBe(201)
  const customerId = (await member.json()).id
  const customerPath = `/merchant/customers/${customerId}?branch=${branchId}`
  await page.goto(customerPath)
  const proximity = page.getByRole('switch', { name: 'Proximity Notifications' })
  await expect(proximity).toBeChecked()
  await proximity.click()
  await expect(proximity).not.toBeChecked()
  await expect(
    page.getByText(/preference applies when an Apple Wallet card is issued/),
  ).toBeVisible()
  const reward = await page.request.post('/api/v1/my/rewards', {
    headers,
    data: {
      name_en: 'Espresso reward',
      name_ar: 'مكافأة إسبريسو',
      reward_type: 'FREE_ITEM',
      points_required: 10,
    },
  })
  expect(reward.status()).toBe(201)
  await page.goto(`/merchant?branch=${branchId}`)
  const dialog = page.getByRole('dialog')
  await page.getByRole('button', { name: 'Earn stamps', exact: true }).click()
  await dialog.getByLabel('Customer card code or phone number').fill('+1 (202) 555-0169')
  await dialog.getByRole('button', { name: 'Find customer' }).click()
  await dialog.getByRole('button', { name: 'Espresso', exact: true }).click()
  await dialog.getByLabel('Quantity for Espresso').fill('13')
  await dialog.getByLabel('Purchase amount (ILS)').fill('45.50')
  await dialog.getByRole('button', { name: 'Preview' }).click()
  await expect(dialog.getByText('Stamps to earn: 13')).toBeVisible()
  await expect(dialog.getByText('Balance after confirmation: 13 stamps')).toBeVisible()
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(dialog).toHaveCount(0)
  await page.getByRole('button', { name: 'Redeem stamps', exact: true }).click()
  await dialog.getByLabel('Customer card code or phone number').fill('+12025550169')
  await dialog.getByRole('button', { name: 'Find customer' }).click()
  await dialog.getByRole('button', { name: /Espresso reward/ }).click()
  await expect(dialog.getByText('Balance after confirmation: 3 stamps')).toBeVisible()
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(dialog).toHaveCount(0)
  const customer = await page.request.get(`/api/v1/my/customers/${customerId}`)
  expect(customer.status()).toBe(200)
  const detail: components['schemas']['CustomerDetail'] = await customer.json()
  expect(detail.loyalty?.points_balance).toBe(3)
  await page.goto(customerPath)
  await expect(proximity).not.toBeChecked()
  await proximity.click()
  await expect(proximity).toBeChecked()
  await page.goto(`/merchant/customers/${customerId}?tab=balances&branch=${branchId}`)
  await expect(page.getByRole('link', { name: 'Stamps & Balances' })).toBeVisible()
  await expect(page.getByText('Total available stamps')).toBeVisible()
  await expect(page.getByText('Total available points')).toHaveCount(0)
  await page.goto('/rewards/authfixture-stamps')
  await expect(page.getByRole('heading', { name: 'Fixture stamps' })).toBeVisible()
  if ((await page.locator('html').getAttribute('lang')) === 'ar') {
    await page.getByRole('button', { name: 'English' }).click()
  }
  await expect(page.getByText('Stamps required: 10')).toBeVisible()
})
