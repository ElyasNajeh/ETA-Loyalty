import { expect, test, type Page } from '@playwright/test'

const password = 'Task 02 disposable password!'
const replacement = 'Task 02 updated disposable password!'
const base = '/api/v1'
const devOrigin = 'http://localhost:5173'
const httpsOrigin = 'https://127.0.0.1.nip.io:16443'
const username = (name: string) => `authfixture-${name}`

function fixtureContext(baseURL = devOrigin) {
  return { baseURL, ignoreHTTPSErrors: baseURL === httpsOrigin }
}

async function loginApi(page: Page, name: string, origin = devOrigin, value = password) {
  return page.request.post(`${base}/auth/login`, {
    headers: { Origin: origin },
    data: { username: username(name), password: value },
  })
}

async function signIn(page: Page, name: string, path: string) {
  await page.goto('/login')
  await page.getByText('English', { exact: true }).click()
  await page.getByLabel('Username').fill(` ${username(name).toUpperCase()} `)
  await page.locator('input[name="password"]').fill(password)
  await page.locator('input[name="password"]').press('Enter')
  await expect(page).toHaveURL(new RegExp(`${path}$`))
  await expect(page.getByRole('main').getByText(`Fixture ${name}`, { exact: true })).toBeVisible()
}

for (const [name, path] of [
  ['admin', '/admin'],
  ['active-owner', '/merchant'],
  ['active-employee', '/employee'],
] as const) {
  test(`real ${name} sign-in, role routing and reload`, async ({ page, baseURL }) => {
    await signIn(page, name, path)
    await page.reload()
    await expect(page.getByRole('main').getByText(`Fixture ${name}`, { exact: true })).toBeVisible()
    const cookies = await page.context().cookies([`${baseURL ?? devOrigin}${base}/auth`])
    expect(
      cookies
        .filter(({ name }) => ['access_token', 'refresh_token'].includes(name))
        .map(({ name, path, httpOnly, secure, sameSite }) => ({
          name,
          path,
          httpOnly,
          secure,
          sameSite,
        }))
        .sort((a, b) => a.path.localeCompare(b.path)),
    ).toEqual([
      {
        name: 'access_token',
        path: '/api/v1',
        httpOnly: true,
        secure: baseURL === httpsOrigin,
        sameSite: 'Strict',
      },
      {
        name: 'refresh_token',
        path: '/api/v1/auth',
        httpOnly: true,
        secure: baseURL === httpsOrigin,
        sameSite: 'Strict',
      },
    ])
    expect(await page.evaluate(() => !/(?:access|refresh)_token=/.test(document.cookie))).toBe(true)
    if (name !== 'admin') {
      await expect
        .poll(() =>
          page
            .locator('img')
            .evaluateAll((images) =>
              images.some(
                (image) =>
                  image instanceof HTMLImageElement &&
                  image.src.includes('/merchant/') &&
                  image.naturalWidth > 0,
              ),
            ),
        )
        .toBe(true)
    }
  })
}

test('real CSRF rejects requests without a trusted Origin', async ({ page }) => {
  const rejected = await page.request.post(`${base}/auth/login`, {
    data: { username: username('admin'), password },
  })
  expect(rejected.status()).toBe(403)
  expect((await page.request.get(`${base}/auth/me`)).status()).toBe(401)
})

test('real employee branding and account navigation use the signed-in assignment', async ({
  page,
}) => {
  await signIn(page, 'active-employee', '/employee')
  const names = await page.request.get(`${base}/my/merchant/branding`)
  expect(names.status()).toBe(200)
  expect(await names.json()).toMatchObject({
    merchant: { name: 'Fixture active' },
    branch: { name: 'Fixture branch' },
  })
  expect((await page.request.get(`${base}/my/merchant`)).status()).toBe(403)
  await page.getByText('English', { exact: true }).click()
  const navigation = page.getByRole('navigation', { name: 'Workspace navigation' })
  await navigation.getByRole('link', { name: 'Settings', exact: true }).click()
  await expect(page.getByRole('main').getByText('Fixture branch', { exact: true })).toBeVisible()
  await page.getByRole('main').getByRole('link', { name: 'Appearance' }).click()
  await expect(page).toHaveURL(/\/employee\/settings\?tab=appearance$/)
  await expect(page.getByRole('heading', { name: 'Appearance', exact: true })).toBeVisible()
  await page.goto('/admin/account')
  await expect(page.getByRole('heading', { name: 'Access denied' })).toBeVisible()
})

test('real proxy supports direct workspace navigation and production CSP', async ({
  page,
  baseURL,
}) => {
  const violations: string[] = []
  page.on('console', (message) => {
    if (message.type() === 'error' && /content security policy/i.test(message.text()))
      violations.push(message.text())
  })
  const shell = await page.goto('/admin/account')
  expect(shell?.status()).toBe(200)
  if (baseURL === httpsOrigin) {
    expect(shell?.headers()['content-security-policy']).toContain("frame-ancestors 'none'")
    expect(shell?.headers()['cache-control']).toBe('no-cache')
    expect(await page.evaluate(() => window.isSecureContext)).toBe(true)
  }
  await expect(page).toHaveURL(/\/login$/)
  expect(violations).toEqual([])
})

test('real disabled accounts and tenant restrictions, and read-only owner access', async ({
  page,
  browser,
  baseURL,
}) => {
  const origin = baseURL ?? devOrigin
  for (const name of ['disabled', 'disabled-merchant-owner', 'disabled-branch-employee']) {
    const result = await loginApi(page, name, origin)
    expect(result.status()).toBe(401)
    expect(await result.json()).toMatchObject({ code: 'INVALID_CREDENTIALS' })
  }
  for (const [name, code] of [
    ['expired-employee', 'SUBSCRIPTION_EXPIRED'],
    ['uncovered-employee', 'BRANCH_NOT_COVERED'],
  ] as const) {
    const result = await loginApi(page, name, origin)
    expect(result.status()).toBe(403)
    expect(await result.json()).toMatchObject({ code })
  }
  const owner = await browser.newPage(fixtureContext(origin))
  try {
    await signIn(owner, 'expired-owner', '/merchant')
    expect((await owner.request.get(`${base}/my/merchant`)).status()).toBe(200)
    expect((await owner.request.get(`${base}/my/merchant/branding/logo`)).status()).toBe(403)
    expect(
      (
        await owner.request.patch(`${base}/my/merchant`, {
          headers: { Origin: origin },
          data: { phone: null },
        })
      ).status(),
    ).toBe(403)
  } finally {
    await owner.close()
  }
})

test('real expiration and one coordinated rotation across two tabs', async ({ page }) => {
  test.setTimeout(105_000)
  await signIn(page, 'rotation', '/admin')
  const other = await page.context().newPage()
  await other.goto('/admin')
  await expect(other.getByRole('main').getByText('Fixture rotation')).toBeVisible()
  await expect
    .poll(async () => (await page.request.get(`${base}/auth/me`)).status(), {
      timeout: 75_000,
      intervals: [2_000],
    })
    .toBe(401)
  let rotations = 0
  page.context().on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === `${base}/auth/refresh`)
      rotations++
  })
  await Promise.all([page.reload(), other.reload()])
  await expect(page.getByRole('main').getByText('Fixture rotation')).toBeVisible()
  await expect(other.getByRole('main').getByText('Fixture rotation')).toBeVisible()
  expect(rotations).toBe(1)
  expect((await page.request.get(`${base}/auth/me`)).status()).toBe(200)
})

test('renewal works in a single tab with local storage disabled', async ({ page }) => {
  await page.context().addInitScript(() => {
    Object.defineProperty(window, 'localStorage', {
      get() {
        throw new DOMException('Storage disabled', 'SecurityError')
      },
    })
  })
  await signIn(page, 'rotation', '/admin')
  await page.context().clearCookies({ name: 'access_token' })
  const renewed = page.waitForResponse(
    (response) => new URL(response.url()).pathname === `${base}/auth/refresh`,
  )
  await page.reload()
  expect((await renewed).status()).toBe(200)
  await expect(page.getByRole('main').getByText('Fixture rotation')).toBeVisible()
})

for (const blocked of ['locks', 'indexedDB']) {
  test(`unavailable ${blocked} keeps rotation fail-closed`, async ({ page }) => {
    await page.context().addInitScript((feature) => {
      Object.defineProperty(feature === 'locks' ? navigator : window, feature, { value: undefined })
    }, blocked)
    await signIn(page, 'rotation', '/admin')
    await page.context().clearCookies({ name: 'access_token' })
    let rotations = 0
    page.on('request', (request) => {
      if (new URL(request.url()).pathname === `${base}/auth/refresh`) rotations++
    })
    await page.reload()
    await expect(page).toHaveURL(/\/login$/)
    expect(rotations).toBe(0)
  })
}

for (const action of ['logout', 'all', 'password']) {
  test(`real ${action} ends the correct sessions`, async ({ page, browser, baseURL }) => {
    const origin = baseURL ?? devOrigin
    const other = await browser.newPage(fixtureContext(origin))
    try {
      expect((await loginApi(other, action, origin)).status()).toBe(200)
      await signIn(page, action, '/admin')
      await page.getByText('English', { exact: true }).click()
      await page.getByRole('main').getByRole('link', { name: 'Account settings' }).click()
      if (action === 'password') {
        await page.locator('input[name="current_password"]').fill(password)
        await page.locator('input[name="new_password"]').fill(replacement)
        await page.locator('input[name="password_confirmation"]').fill(replacement)
        await page.getByRole('button', { name: 'Change password', exact: true }).click()
        await page.getByRole('alertdialog').getByRole('button', { name: 'Change password' }).click()
      } else if (action === 'all') {
        await page.getByRole('button', { name: 'Sign out on all devices' }).click()
        await page
          .getByRole('alertdialog')
          .getByRole('button', { name: 'Sign out on all devices' })
          .click()
      } else {
        await page.getByRole('button', { name: 'Sign out', exact: true }).click()
      }
      await expect(page).toHaveURL(/\/login$/)
      expect((await page.request.get(`${base}/auth/me`)).status()).toBe(401)
      expect((await other.request.get(`${base}/auth/me`)).status()).toBe(
        action === 'logout' ? 200 : 401,
      )
      await other.goto('/admin')
      await expect(other).toHaveURL(action === 'logout' ? /\/admin$/ : /\/login$/)
      if (action === 'password') {
        expect((await loginApi(page, action, origin)).status()).toBe(401)
        expect((await loginApi(page, action, origin, replacement)).status()).toBe(200)
      }
    } finally {
      await other.close()
    }
  })
}
