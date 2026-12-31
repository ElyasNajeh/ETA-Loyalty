import { expect, test } from '@playwright/test'

test('real subscription workspace grants an independent trial and records an atomic mixed-branch checkout', async ({
  page,
  browser,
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
  const unique = `${Date.now().toString(36)}-${info.project.name}`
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
  const { id: merchant, first_branch: first } = await created.json()
  const path = `/admin/merchants/${merchant}/subscription`
  const api = `/api/v1/merchants/${merchant}/subscription`
  await page.goto(`/admin/merchants/${merchant}/branches/new`)
  await page.getByLabel('Name in Arabic').fill('الفرع الشمالي')
  await page.getByLabel('Name in English').fill('North Branch')
  await page.getByLabel('Address in Arabic').fill('الشارع الرئيسي')
  await page.getByLabel('Address in English').fill('Main Street')
  await page.getByRole('button', { name: 'Add branch' }).click()
  await expect(
    page.getByText('The branch was created without subscription coverage.'),
  ).toBeVisible()
  await page.getByRole('link', { name: 'Manage branch subscription' }).click()
  await expect(page).toHaveURL(new RegExp(`${path}/branches/`))
  const second = new URL(page.url()).pathname.split('/').at(-1)
  const openSecond = await (await page.request.get(`${api}/branches/${second}`)).json()
  expect(openSecond.status).toBe('INACTIVE')
  await page.goto(`${path}/branches/${first.id}`)
  await page.getByRole('button', { name: 'Grant trial', exact: true }).click()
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
  const request = {
    subscription_type: 'ANNUAL',
    payment_type: 'NEW_SUBSCRIPTION',
    branch_ids: [second],
  }
  const before = await page.request.post(`${api}/purchase/preview`, {
    headers: { Origin: origin },
    data: request,
  })
  expect(before.status()).toBe(200)
  expect((await before.json()).final_price).toBe('400.00')
  const trial = await (await page.request.get(`${api}/branches/${first.id}`)).json()
  await page.getByRole('button', { name: 'Activate subscription' }).click()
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

  const after = await (await page.request.get(`${api}/branches/${first.id}`)).json()
  expect(after.status).toBe('TRIAL')
  expect(after.period.expires_at).toBe(trial.period.expires_at)
  await page.goto(`${path}/branches/${second}`)
  await page.getByRole('button', { name: 'Activate subscription' }).click()
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(page.getByText('$200.00', { exact: true }).first()).toBeVisible()
  await page.goto(path)
  await page.getByRole('button', { name: 'Process multiple branches' }).click()
  await page.getByRole('checkbox', { name: /Main Branch/ }).check()
  await page.getByRole('checkbox', { name: /North Branch/ }).check()
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(page.getByText('$600.00', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Review payment' }).click()
  const batchResponse = page.waitForResponse(
    (response) =>
      response.url().endsWith('/purchase/batch') && response.request().method() === 'POST',
  )
  await page.getByRole('alertdialog').getByRole('button', { name: 'Record payment' }).click()
  const confirmed = await batchResponse
  expect(confirmed.status()).toBe(201)
  const group = await confirmed.json()
  const allocations = new Map(
    group.allocations.map(
      (item: {
        payment: { branch_id: string }
        subscription: { starts_at: string; expires_at: string }
      }) => [item.payment.branch_id, item.subscription],
    ),
  )
  expect(allocations.get(first.id)).toMatchObject({ starts_at: scheduled.items[0].expires_at })
  expect(allocations.get(second)).not.toEqual(allocations.get(first.id))
  const receiptEvent = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download combined receipt' }).click()
  await (await receiptEvent).saveAs(info.outputPath('batch-receipt.pdf'))
  await page.getByRole('link', { name: 'Related payments' }).click()
  await expect(page.getByText('$600.00', { exact: true }).first()).toBeVisible()
  const summary = await (
    await page.request.get('/api/v1/subscriptions/payments/summary', {
      params: { merchant_id: merchant, batch_id: group.id, page_size: 1 },
    })
  ).json()
  expect(summary.count).toBe(1)
  const dashboardResponse = await page.request.get('/api/v1/analytics/admin/dashboard/finance', {
    params: { preset: 'TODAY' },
  })
  expect(dashboardResponse.status()).toBe(200)
  const dashboard = await dashboardResponse.json()
  expect(dashboard.recent).toContainEqual(
    expect.objectContaining({ id: group.id, batch: true, amount: '600.00' }),
  )
  await page.goto('/admin?preset=TODAY')
  await expect(page.getByRole('heading', { name: 'Dashboard', level: 1 })).toBeVisible()
  await page.getByRole('link', { name: 'Revenue and payments' }).click()
  await expect(page.locator(`a[href="/admin/payments?batch_id=${group.id}"]`)).toBeVisible()
  await page
    .getByRole('navigation', { name: 'Dashboard' })
    .getByRole('link', { name: 'Subscriptions' })
    .click()
  await expect(
    page
      .getByRole('region', { name: 'Branch subscriptions' })
      .getByRole('link', { name: 'Paid branches' }),
  ).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: info.outputPath('billing-mobile.png'), fullPage: true })

  const owner = await browser.newContext({
    baseURL: origin,
    ignoreHTTPSErrors: origin === 'https://127.0.0.1.nip.io:16443',
  })
  try {
    const signedIn = await owner.request.post('/api/v1/auth/login', {
      headers: { Origin: origin },
      data: { username: `billing-owner-${unique}`, password: 'Synthetic fixture password!' },
    })
    expect(signedIn.status()).toBe(200)
    const registration = await owner.request.get(`/api/v1/my/branches/${second}/registration`)
    expect(registration.status()).toBe(200)
    const enrollment = new URL((await registration.json()).url).pathname
    await owner.clearCookies()
    const sessionPath = '/api/v1/public/customers/wallet-session'
    expect((await owner.request.get(sessionPath)).status()).toBe(401)
    const enrolled = await owner.request.post(`/api/v1/public/customers${enrollment}`, {
      headers: { Origin: origin },
      data: {
        full_name: 'Disposable Wallet Customer',
        date_of_birth: '1990-02-28',
        phone: '0599 123 456',
      },
    })
    expect(enrolled.status()).toBe(202)
    const session = await owner.request.get(sessionPath)
    expect(session.status()).toBe(200)
    expect(session.headers()['cache-control']).toBe('no-store')
    expect(await session.json()).toMatchObject({
      merchant_slug: `billing-test-${unique}`,
      points: '0',
      promotional_consent: false,
    })
    const enrollmentPage = await owner.newPage()
    await enrollmentPage.setViewportSize({ width: 320, height: 880 })
    await enrollmentPage.goto(enrollment)
    await enrollmentPage.getByRole('button', { name: 'English' }).click()
    await enrollmentPage.getByLabel('Full name').fill('Second Disposable Customer')
    await enrollmentPage.getByLabel('Calling code for local numbers').selectOption('IL')
    await enrollmentPage.getByLabel('Phone number').fill('0599 123 456')
    await enrollmentPage.getByRole('textbox', { name: 'Day' }).fill('29')
    await enrollmentPage.getByRole('textbox', { name: 'Month' }).fill('02')
    await enrollmentPage.getByRole('textbox', { name: 'Year' }).fill('2000')
    const consent = enrollmentPage.getByRole('checkbox', { name: /I agree to receive/ })
    await expect(consent).not.toBeChecked()
    await consent.check()
    await enrollmentPage.getByRole('button', { name: 'Join program' }).click()
    await enrollmentPage.getByRole('button', { name: 'Continue to your card' }).click()
    await expect(enrollmentPage.getByText('Points balance: 0')).toBeVisible()
    await expect(
      enrollmentPage.getByRole('button', { name: 'Turn off promotional updates' }),
    ).toBeVisible()
    expect(
      (await owner.cookies()).find((cookie) => cookie.name === 'customer_proof'),
    ).toMatchObject({
      secure: origin.startsWith('https:'),
      httpOnly: true,
      path: '/api/v1/public/customers',
    })
    await enrollmentPage.getByRole('button', { name: 'Turn off promotional updates' }).click()
    await expect(
      enrollmentPage.getByText('Promotional updates have been turned off.'),
    ).toBeVisible()
    expect(await (await owner.request.get(sessionPath)).json()).toMatchObject({
      promotional_consent: false,
    })
    expect(
      await enrollmentPage.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(320)
  } finally {
    await owner.close()
  }
})
