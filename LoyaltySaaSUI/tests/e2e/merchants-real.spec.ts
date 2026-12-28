import { expect, test, type Page } from '@playwright/test'

const fixturePassword = 'Task 02 disposable password!'
const ownerPassword = 'Task 04.01 disposable owner password!'
const nextPassword = 'Task 04.01 disposable replacement password!'

async function signIn(page: Page, username: string, password = fixturePassword) {
  await page.goto('/login')
  await page.getByRole('button', { name: 'English' }).click()
  await page.getByLabel('Username').fill(username)
  await page.locator('input[name="password"]').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).not.toHaveURL(/\/login$/)
  await page.getByRole('banner').getByRole('button', { name: 'English' }).click()
}

test('real management creates atomically, edits data, uploads a logo, and revokes owner sessions', async ({
  page,
  browser,
  browserName,
  baseURL,
}) => {
  const origin = baseURL ?? 'http://localhost:5173'
  const version = Date.now().toString(36)
  const slug = `qa-market-${version}`
  const username = `qa-owner-${version}`
  const merchantName = `QA Market ${version}`
  await signIn(page, 'authfixture-admin')
  await page.goto('/admin/merchants/new')
  await page.getByLabel('Name in Arabic').fill('متجر التحقق')
  await page.getByLabel('Name in English').fill(merchantName)
  await page.getByLabel('Business type in Arabic').fill('تجزئة')
  await page.getByLabel('Business type in English').fill('Retail')
  await page.getByLabel('Merchant slug').fill(slug)
  await page.getByLabel('Merchant logo').setInputFiles('src/assets/eta.jpg')
  await expect(page.getByRole('img', { name: 'Selected logo preview' })).toBeVisible()
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByLabel('Full name').fill('QA Owner')
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Email').fill(`${username}@example.com`)
  await page.locator('input[name="owner.password"]').fill(ownerPassword)
  await page.locator('input[name="owner.confirmation"]').fill(ownerPassword)
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByLabel('Name in Arabic').fill('الفرع الرئيسي')
  await page.getByLabel('Name in English').fill('QA Main Branch')
  await page.getByLabel('Address in Arabic').fill('الشارع الرئيسي')
  await page.getByLabel('Address in English').fill('Main Street')
  await page.getByLabel('Latitude (−90 to 90)').fill('31.5')
  await page.getByLabel('Longitude (−180 to 180)').fill('35.1')
  await page.getByRole('combobox', { name: 'Monday', exact: true }).selectOption('open')
  const monday = page.getByRole('group', { name: 'Monday', exact: true })
  await monday.getByLabel('Opens').fill('20:00')
  await monday.getByLabel('Closes').fill('02:00')
  await page.getByRole('combobox', { name: 'Tuesday', exact: true }).selectOption('closed')
  await page.getByRole('button', { name: 'Review details' }).click()
  expect((await (await page.request.get(`/api/v1/merchants?search=${slug}`)).json()).total).toBe(0)
  await page.getByRole('button', { name: 'Create merchant' }).click()
  await expect(page.getByRole('heading', { name: 'Merchant created' })).toBeVisible()
  await expect(page.getByText('The merchant logo has been updated.')).toBeVisible()
  await page.getByRole('link', { name: 'View details' }).click()
  await expect(page.getByRole('heading', { name: merchantName })).toBeVisible()
  const id = page.url().split('/').at(-1)
  expect(id).toMatch(/^[0-9a-f-]{36}$/)
  const logo = await page.request.get(`/api/v1/merchants/${id}/logo`)
  expect(logo.headers()['content-type']).toBe('image/png')
  const subscription = await page.request.get(`/api/v1/merchants/${id}/subscription`)
  expect((await subscription.json()).status).toBe('INACTIVE')
  const merchantRow = await (await page.request.get(`/api/v1/merchants/${id}`)).json()
  const branches = await (await page.request.get(`/api/v1/merchants/${id}/branches`)).json()
  expect(branches.items).toHaveLength(1)
  expect(branches.items[0].working_hours).toEqual({
    mon: [{ opens: '20:00', closes: '02:00' }],
    tue: [],
  })
  const duplicateSlug = `rollback-${version}`
  const duplicate = await page.request.post('/api/v1/merchants', {
    headers: { Origin: origin },
    data: {
      slug: duplicateSlug,
      name_ar: merchantRow.name_ar,
      name_en: merchantRow.name_en,
      business_type_ar: merchantRow.business_type_ar,
      business_type_en: merchantRow.business_type_en,
      owner: {
        username,
        full_name: 'Duplicate Owner',
        email: `${duplicateSlug}@example.com`,
        password: ownerPassword,
      },
      first_branch: {
        name_ar: 'فرع',
        name_en: 'Branch',
        address_ar: 'الشارع',
        address_en: 'Street',
      },
    },
  })
  expect(duplicate.status()).toBe(409)
  expect((await duplicate.json()).code).toBe('USERNAME_IN_USE')
  expect(
    (await (await page.request.get(`/api/v1/merchants?search=${duplicateSlug}`)).json()).total,
  ).toBe(0)

  await page.getByRole('link', { name: 'Edit merchant' }).click()
  await page.getByLabel('Phone', { exact: true }).fill('+970 599 333 444')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText('Merchant information updated.')).toBeVisible()
  await page.getByRole('link', { name: 'Branches', exact: true }).click()
  await expect(
    page.getByRole('table', { name: 'Branches' }).getByText('QA Main Branch'),
  ).toBeVisible()
  await page.getByRole('link', { name: 'Add branch' }).click()
  await page.getByLabel('Name in Arabic').fill('الفرع الثاني')
  await page.getByLabel('Name in English').fill('QA Second Branch')
  await page.getByLabel('Address in Arabic').fill('الحي الشمالي')
  await page.getByLabel('Address in English').fill('North District')
  await page.getByRole('button', { name: 'Add branch' }).click()
  await expect(page.getByRole('heading', { name: 'Branch added' })).toBeVisible()
  await page
    .getByRole('navigation', { name: 'Merchant sections' })
    .getByRole('link', { name: 'Branches' })
    .click()
  const secondBranch = page.getByRole('row').filter({ hasText: 'QA Second Branch' })
  await secondBranch.getByRole('link', { name: 'Edit' }).click()
  if (browserName === 'chromium') {
    await page.context().grantPermissions(['geolocation'], { origin })
    await page.context().setGeolocation({ latitude: 31.52, longitude: 35.11, accuracy: 18 })
    await page.getByRole('button', { name: 'Use my current location' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Reported accuracy' })).toHaveText(
      'Reported accuracy: 18 meters',
    )
  } else {
    await page.getByLabel('Latitude').fill('31.52')
    await page.getByLabel('Longitude').fill('35.11')
  }
  await page.getByLabel('Phone').fill('+970 599 555 666')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText('Branch information updated.')).toBeVisible()
  const savedBranch = await page.request.get(
    `/api/v1/merchants/${id}/branches/${page.url().split('/').at(-2)}`,
  )
  expect(await savedBranch.json()).toMatchObject({
    latitude: 31.52,
    longitude: 35.11,
    proximity_enabled: false,
  })
  await page.getByRole('button', { name: 'Deactivate' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Deactivate' }).click()
  await expect(page.getByRole('button', { name: 'Activate', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Activate', exact: true }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Activate', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Deactivate', exact: true })).toBeVisible()
  await page.getByRole('link', { name: 'Merchant Owner', exact: true }).click()
  await expect(page.getByText('QA Owner')).toBeVisible()
  await page.getByRole('button', { name: 'Edit owner information' }).click()
  await page.getByLabel('Full name').fill('QA Owner Updated')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText('QA Owner Updated')).toBeVisible()

  const owner = await browser.newPage({
    baseURL: origin,
    ignoreHTTPSErrors: origin.startsWith('https:'),
  })
  try {
    await signIn(owner, username, ownerPassword)
    expect((await owner.request.get(`/api/v1/merchants/${id}/owner`)).status()).toBe(403)
    await page.getByRole('button', { name: 'Reset owner password' }).click()
    await page.locator('input[name="new_password"]').fill(nextPassword)
    await page.locator('input[name="password_confirmation"]').fill(nextPassword)
    await page.getByRole('button', { name: 'Reset owner password' }).click()
    await page
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Reset owner password' })
      .click()
    await expect(
      page.getByText('The owner’s password has been reset and their sessions have ended.'),
    ).toBeVisible()
    expect((await owner.request.get('/api/v1/auth/me')).status()).toBe(401)
  } finally {
    await owner.close()
  }
})

test('real employee profile requires the password and preserves username and branch', async ({
  page,
  browser,
  baseURL,
}) => {
  const origin = baseURL ?? 'http://localhost:5173'
  const name = `qa-profile-${Date.now().toString(36)}`
  const initialName = `${name}-initial`
  const context = await browser.newContext({
    baseURL: origin,
    ignoreHTTPSErrors: origin.startsWith('https:'),
  })
  try {
    const login = await context.request.post('/api/v1/auth/login', {
      headers: { Origin: origin },
      data: { username: 'authfixture-active-owner', password: fixturePassword },
    })
    expect(login.status()).toBe(200)
    const branches = await (await context.request.get('/api/v1/my/branches')).json()
    const created = await context.request.post('/api/v1/my/employees', {
      headers: { Origin: origin },
      data: {
        username: initialName,
        full_name: 'QA profile fixture',
        email: `${initialName}@example.com`,
        password: fixturePassword,
        branch_id: branches.items[0].id,
      },
    })
    expect(created.status()).toBe(201)
  } finally {
    await context.close()
  }
  await signIn(page, initialName)
  const original = await (await page.request.get('/api/v1/auth/me')).json()
  await page.goto('/employee/account')
  await page.getByRole('button', { name: 'Edit account information' }).click()
  const account = page.getByRole('region', { name: 'Account information' })
  await account.getByLabel('Full name').fill('Updated QA Employee')
  await expect(account.getByLabel('Username')).toHaveAttribute('readonly', '')
  await account.getByLabel('Current password').fill('wrong fixture password')
  await account.getByRole('button', { name: 'Save changes' }).click()
  await expect(account.getByRole('alert')).toHaveText('The current password is incorrect.')
  expect(await (await page.request.get('/api/v1/auth/me')).json()).toEqual(original)
  await account.getByLabel('Current password').fill(fixturePassword)
  await account.getByRole('button', { name: 'Save changes' }).click()
  await expect(account.getByText('Updated QA Employee')).toBeVisible()
  expect(await (await page.request.get('/api/v1/auth/me')).json()).toMatchObject({
    id: original.id,
    merchant_id: original.merchant_id,
    branch_id: original.branch_id,
    email: original.email,
    username: initialName,
  })
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.getByLabel('Username').fill(initialName)
  await page.locator('input[name="password"]').fill(fixturePassword)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/employee\/settings$/)
  await expect(account.getByText('Updated QA Employee')).toBeVisible()
})

test('real merchant birthday drafts and employee permission boundaries through the production proxy', async ({
  page,
  browser,
  baseURL,
}) => {
  const origin = baseURL ?? 'http://localhost:5173'
  await signIn(page, 'authfixture-birthday-owner')
  const branchResponse = await page.request.get('/api/v1/my/branches')
  expect(branchResponse.status()).toBe(200)
  const branch = (await branchResponse.json()).items[0]
  const birthday = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Hebron',
    dateStyle: 'short',
  })
    .format(new Date())
    .replace(/^\d{4}/, '2000')
  const phoneSuffix = (Date.now() % 1000).toString().padStart(3, '0')
  const customer = await page.request.post('/api/v1/my/customers', {
    headers: { Origin: origin },
    data: {
      full_name: 'QA birthday customer',
      phone: `+12025558${phoneSuffix}`,
      date_of_birth: birthday,
      registration_branch_id: branch.id,
    },
  })
  expect(customer.status()).toBe(201)
  const draft = await page.request.post('/api/v1/my/marketing/campaigns', {
    headers: { Origin: origin },
    data: {
      name: 'QA birthday draft',
      title_ar: 'عرض تجريبي',
      title_en: 'Birthday offer',
      message_ar: 'رسالة تجريبية',
      message_en: 'Birthday offer for program members',
      target_type: 'ALL_CUSTOMERS',
      audience_filters: { birthday: 'THIS_MONTH', branch_ids: [branch.id] },
    },
  })
  expect(draft.status()).toBe(201)
  const { id } = await draft.json()
  const audience = await page.request.get(`/api/v1/my/marketing/campaigns/${id}/preview`)
  expect(audience.status()).toBe(200)
  expect((await audience.json()).targeted_customers).toBeGreaterThanOrEqual(1)
  await page.goto(`/merchant/marketing/${id}?tab=audience`)
  await expect(page.getByRole('heading', { name: 'QA birthday draft' })).toBeVisible()
  await expect(page.getByRole('main').getByText('Birthday this month')).toBeVisible()
  await expect(page.getByRole('main').getByText('Fixture branch', { exact: true })).toBeVisible()
  const context = await browser.newContext({
    baseURL: origin,
    ignoreHTTPSErrors: origin.startsWith('https:'),
  })
  try {
    const employee = await context.newPage()
    await signIn(employee, 'authfixture-birthday-employee')
    await expect(
      employee.getByRole('main').getByText('Fixture branch', { exact: true }),
    ).toBeVisible()
    await employee.goto('/employee/service')
    await expect(employee.getByRole('heading', { name: 'Access denied' })).toBeVisible()
    expect((await employee.request.get('/api/v1/my/marketing/campaigns')).status()).toBe(403)
    expect((await employee.request.get('/api/v1/my/loyalty/settings')).status()).toBe(403)
  } finally {
    await context.close()
  }
})
