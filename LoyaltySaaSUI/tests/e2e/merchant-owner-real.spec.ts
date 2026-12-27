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
