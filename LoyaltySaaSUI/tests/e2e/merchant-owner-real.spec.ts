import { expect, test } from '@playwright/test'
import type { components } from '../../src/lib/api/generated'

test('real owner registers, earns and redeems in an explicitly selected branch', async ({
  page,
  baseURL,
}) => {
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
})
