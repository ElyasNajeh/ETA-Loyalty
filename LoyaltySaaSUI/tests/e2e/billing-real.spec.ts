import { expect, test } from '@playwright/test'

test('real subscription workspace grants a trial, records prepaid coverage, and upgrades a created branch separately', async ({
  page,
  baseURL,
}, info) => {
  test.setTimeout(105_000)
  const origin = baseURL ?? 'http://localhost:5173'
  const login = await page.request.post('/api/v1/auth/login', {
    headers: { Origin: origin },
    data: { username: 'authfixture-admin', password: 'Task 02 disposable password!' },
  })
  expect(login.status()).toBe(200)
  const actor = await login.json()
  await page.addInitScript(
    (id) =>
      localStorage.setItem(
        `loyaltysaas.preferences.v1.account.${id}`,
        JSON.stringify({ language: 'en', theme: 'light', primary: '#1E3A5F' }),
      ),
    actor.id,
  )
  const unique = Date.now().toString(36)
  const created = await page.request.post('/api/v1/merchants', {
    headers: { Origin: origin },
    data: {
      name_en: `Cedar Market ${unique}`,
      name_ar: 'أسواق الأرز',
      slug: `billing-test-${unique}`,
      business_type_en: 'Retail',
      business_type_ar: 'تجزئة',
      owner: {
        full_name: 'Fixture Owner',
        username: `billing-owner-${unique}`,
        email: `owner-${unique}@example.com`,
        password: 'Synthetic fixture password!',
      },
      first_branch: {
        name_en: 'Main Branch',
        name_ar: 'الفرع الرئيسي',
        address_en: 'Old Town',
        address_ar: 'البلدة القديمة',
      },
    },
  })
  expect(created.status()).toBe(201)
  const { id: merchant } = await created.json()
  const path = `/admin/merchants/${merchant}/subscription`
  const api = `/api/v1/merchants/${merchant}/subscription`
  await page.goto(path)
  await page.getByRole('button', { name: 'Grant trial', exact: true }).click()
  await page.getByRole('checkbox', { name: /Main Branch/ }).check()
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(page.getByText('$0.00', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Grant trial', exact: true }).first().click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Grant trial' }).click()
  await page.getByRole('button', { name: 'Extend trial' }).click()
  await page.getByLabel('Additional days').fill('2')
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(page.getByText('Current expiration', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Extend trial', exact: true }).first().click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Extend trial' }).click()
  await expect(page.getByRole('button', { name: 'Activate subscription' })).toBeEnabled()
  const trial = await (await page.request.get(`${api}/workspace`)).json()
  await page.getByRole('button', { name: 'Activate subscription' }).click()
  await page.getByRole('checkbox', { name: /Main Branch/ }).check()
  await page.getByLabel('Payment notes').fill('دفعة نقدية لتغطية الفرع الرئيسي · Paid in full')
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(page.getByText('$400.00', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Review payment' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Record payment' }).click()
  await expect(page.getByRole('button', { name: 'Download receipt' })).toBeVisible()
  const confirming = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download receipt' }).click()
  const receipt = await confirming
  expect(receipt.suggestedFilename()).toMatch(/^ETA-[a-f0-9-]+\.pdf$/)
  await receipt.saveAs(info.outputPath('bilingual-receipt.pdf'))
  await page.screenshot({ path: info.outputPath('billing-desktop.png') })
  const scheduled = await (
    await page.request.get('/api/v1/subscriptions/periods', {
      params: { merchant_id: merchant, scheduled: true },
    })
  ).json()
  expect(scheduled.items[0].starts_at).toBe(trial.period.expires_at)

  await page.goto(`/admin/merchants/${merchant}/branches/new`)
  await page.getByLabel('Name in Arabic').fill('الفرع الشمالي')
  await page.getByLabel('Name in English').fill('North Branch')
  await page.getByLabel('Address in Arabic').fill('الشارع الرئيسي')
  await page.getByLabel('Address in English').fill('Main Street')
  await page.getByRole('button', { name: 'Add branch' }).click()
  await expect(
    page.getByText('The branch was created without subscription coverage.'),
  ).toBeVisible()
  await page.getByRole('link', { name: 'Review subscription upgrade' }).click()
  await expect(page).toHaveURL(new RegExp(`${path}\\?branch=`))
  await page.getByRole('button', { name: 'Upgrade prepaid period' }).click()
  await page.getByRole('radio', { name: /North Branch/ }).check()
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(
    page.getByText('This prepaid period uses the full additional-branch price.'),
  ).toBeVisible()
  await expect(page.getByText('$200.00', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Review payment' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Record payment' }).click()
  await expect(page.getByRole('button', { name: 'Download receipt' })).toBeVisible()
  const upgradeDownload = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download receipt' }).click()
  await (await upgradeDownload).saveAs(info.outputPath('upgrade-receipt.pdf'))
  await page
    .getByRole('navigation', { name: 'Subscription sections' })
    .getByRole('link', { name: 'Payments' })
    .click()
  await expect(page.getByText('$600.00', { exact: true }).first()).toBeVisible()
  const summaries = await (
    await page.request.get('/api/v1/subscriptions/payments/summary', {
      params: { merchant_id: merchant, page_size: 1 },
    })
  ).json()
  expect(summaries.count).toBe(2)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: info.outputPath('billing-mobile.png'), fullPage: true })
})
