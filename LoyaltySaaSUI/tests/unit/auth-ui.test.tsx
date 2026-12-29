import { useQueryClient } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { StrictMode } from 'react'
import { createMemoryRouter } from 'react-router'
import { beforeAll, beforeEach, expect, test } from 'vitest'
import { routes } from '@/app/router'
import { SessionApp } from '@/app/session-app'
import { useIdentity, useSession } from '@/features/auth/context'
import { RequireAccess, SessionGate } from '@/features/auth/guards'
import { AuthProvider } from '@/features/auth/provider'
import { writePreferences, defaults } from '@/features/preferences/preferences'
import { fixtureIdentity, problem } from '../fixtures/auth'
import { dashboard } from '../fixtures/dashboard'
import { ownerDashboard } from '../fixtures/merchant-workspace'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1'

beforeEach(() => {
  server.use(
    ...Object.entries(dashboard).map(([path, data]) =>
      http.get(`${base}${path}`, () => HttpResponse.json(data)),
    ),
    http.get(`${base}/my/merchant/branding`, () =>
      HttpResponse.json({ merchant: { name: 'Fixture shop' }, branch: { name: 'Main branch' } }),
    ),
    http.get(`${base}/analytics/merchant/dashboard`, () => HttpResponse.json(ownerDashboard)),
    http.get(`${base}/analytics/employee/overview`, ({ request }) => {
      const params = new URL(request.url).searchParams
      expect(params.get('preset')).toBe('TODAY')
      expect(params.get('limit')).toBe('5')
      return HttpResponse.json({
        registrations: null,
        transactions: null,
        earned_points: null,
        redeemed_points: null,
        visits: null,
        redemptions: null,
        recent: [],
      })
    }),
  )
})

beforeAll(async () => {
  // Browser tests exercise the production chunk loading. Load the real route modules in this test runner.
  await Promise.all([
    import('@/features/workspace/workspace-shell'),
    import('@/features/workspace/route-feedback'),
    import('@/features/auth/account-page'),
  ])
}, 15_000)

test('editing an account maps duplicate email to its field and updates the existing workspace', async () => {
  const identity = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en', primary: '#0F766E' }, identity.id)
  let attempted = 0
  let checks = 0
  const reference = '27a43004-cd92-4992-97d9-c222caba7e61'
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.post(`${base}/auth/me/email-verification`, async ({ request }) => {
      expect(await request.json()).toEqual({ email: 'new@example.com', language: 'en' })
      return HttpResponse.json(
        {
          challenge_id: reference,
          delivery: 'accepted',
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          resend_at: new Date(Date.now() + 60_000).toISOString(),
        },
        { status: 202 },
      )
    }),
    http.post(`${base}/auth/me/email-verification/verify`, async ({ request }) => {
      expect(await request.json()).toEqual({
        challenge_id: reference,
        email: 'new@example.com',
        code: checks === 0 ? '111111' : '000042',
      })
      return ++checks === 1
        ? HttpResponse.json(problem('EMAIL_CODE_INVALID'), { status: 422 })
        : HttpResponse.json({ expires_at: new Date(Date.now() + 300_000).toISOString() })
    }),
    http.patch(`${base}/auth/me`, async ({ request }) => {
      expect(await request.json()).toEqual({
        full_name: 'Updated user',
        username: identity.username,
        email: 'new@example.com',
        current_password: 'current password',
        email_verification_id: reference,
      })
      return ++attempted === 1
        ? HttpResponse.json(problem('EMAIL_IN_USE'), { status: 409 })
        : HttpResponse.json({ ...identity, full_name: 'Updated user', email: 'new@example.com' })
    }),
  )
  const router = createMemoryRouter(routes, { initialEntries: ['/admin/account'] })
  const user = userEvent.setup()
  render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  const editAccount = await screen.findByRole(
    'button',
    { name: 'Edit account information' },
    { timeout: 3_000 },
  )
  await user.click(editAccount)
  const profile = within(screen.getByRole('region', { name: 'Account information' }))
  expect(profile.getByRole('button', { name: 'Save changes' })).toBeDisabled()
  await user.clear(profile.getByLabelText(/Full name/))
  await user.type(profile.getByLabelText(/Full name/), 'Updated user')
  const email = profile.getByRole('textbox', { name: /^Email/ })
  await user.clear(email)
  await user.type(email, 'new@example.com')
  expect(profile.queryByLabelText(/Current password/)).toBeNull()
  expect(profile.getByRole('button', { name: 'Save changes' })).toBeDisabled()
  await user.click(profile.getByRole('button', { name: 'Send verification code' }))
  const code = await profile.findByRole('textbox', { name: /Verification code/ })
  expect(profile.getByRole('button', { name: /Resend in/ })).toBeDisabled()
  await user.type(code, '111111')
  await user.click(profile.getByRole('button', { name: 'Verify code' }))
  expect(await profile.findByRole('alert')).toHaveTextContent('That code is incorrect')
  await user.clear(code)
  await user.type(code, '٠٠٠٠٤٢')
  await user.click(profile.getByRole('button', { name: 'Verify code' }))
  await user.type(await profile.findByLabelText(/Current password/), 'current password')
  await user.click(profile.getByRole('button', { name: 'Save changes' }))
  expect(await profile.findByRole('alert')).toHaveTextContent(
    'This email address is already in use.',
  )
  expect(email).toHaveFocus()
  await user.click(profile.getByRole('button', { name: 'Save changes' }))
  expect(await profile.findByText('Updated user')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Account menu for Updated user' })).toBeVisible()
  expect(profile.queryByLabelText(/Current password/)).toBeNull()
  expect(document.documentElement.style.getPropertyValue('--primary')).toBe('#0F766E')
}, 15_000)

test('shared account screen verifies identity and confirms password change', async () => {
  const identity = fixtureIdentity()
  let update: unknown
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.put(`${base}/auth/password`, async ({ request }) => {
      update = await request.json()
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const router = createMemoryRouter(routes, { initialEntries: ['/admin/account'] })
  const user = userEvent.setup()
  const { container } = render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  expect(
    await screen.findByRole('heading', { name: 'إعدادات الحساب' }, { timeout: 4000 }),
  ).toBeVisible()
  expect(await within(screen.getByRole('main')).findByText(identity.full_name)).toBeVisible()
  await user.click(screen.getByText('English', { exact: true }))
  const current = container.querySelector<HTMLInputElement>('input[name="current_password"]')
  const next = container.querySelector<HTMLInputElement>('input[name="new_password"]')
  const confirmation = container.querySelector<HTMLInputElement>(
    'input[name="password_confirmation"]',
  )
  if (!current || !next || !confirmation) throw new Error('Missing password fields')
  await user.type(current, ' current ')
  await user.type(next, ' new password ')
  await user.type(confirmation, ' new password ')
  const [showCurrentPassword] = screen.getAllByRole('button', { name: 'Show password' })
  if (!showCurrentPassword) throw new Error('Missing password visibility control')
  await user.click(showCurrentPassword)
  expect(current).toHaveAttribute('type', 'text')
  await user.click(screen.getByRole('button', { name: 'Change password' }))
  expect(await screen.findByRole('alertdialog')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(update).toBeUndefined()
  await user.click(screen.getByRole('button', { name: 'Change password' }))
  await user.click(
    within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Change password' }),
  )
  expect(
    await screen.findByRole('button', { name: 'تسجيل الدخول' }, { timeout: 4000 }),
  ).toBeVisible()
  expect(update).toEqual({
    current_password: ' current ',
    new_password: ' new password ',
    password_confirmation: ' new password ',
  })
  expect(router.state.location.pathname).toBe('/login')
})

test('shows denied coverage separately from sign-in and allows session revalidation', async () => {
  const identity = fixtureIdentity('EMPLOYEE', 'covered-worker')
  writePreferences({ ...defaults, language: 'en' })
  let covered = false
  server.use(
    http.get(`${base}/auth/me`, () =>
      covered
        ? HttpResponse.json(identity)
        : HttpResponse.json(problem('BRANCH_NOT_COVERED'), { status: 403 }),
    ),
  )
  const router = createMemoryRouter(routes, { initialEntries: ['/employee'] })
  const user = userEvent.setup()
  render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  expect(
    await screen.findByRole('heading', { name: 'Account access is restricted' }, { timeout: 4000 }),
  ).toBeVisible()
  expect(screen.queryByText(identity.full_name)).toBeNull()
  expect(screen.queryByRole('button', { name: 'Sign in' })).toBeNull()
  covered = true
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('heading', { name: identity.full_name })).toBeVisible()
})

test('normalizes the login error and replaces a foreign return path with the verified workspace', async () => {
  let allowed = false
  const identity = fixtureIdentity('MERCHANT_OWNER', 'merchant-owner')
  server.use(
    http.get(`${base}/auth/me`, () =>
      HttpResponse.json(problem('AUTHENTICATION_REQUIRED'), { status: 401 }),
    ),
    http.post(`${base}/auth/login`, () =>
      allowed
        ? HttpResponse.json(identity)
        : HttpResponse.json(problem('INVALID_CREDENTIALS'), { status: 401 }),
    ),
    http.get(`${base}/my/merchant`, () => HttpResponse.json({ name: 'Fixture shop', logo: null })),
  )
  const router = createMemoryRouter(routes, {
    initialEntries: [{ pathname: '/login', state: { returnTo: '//foreign.test' } }],
  })
  const user = userEvent.setup()
  const { container } = render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  await user.click(await screen.findByText('English', { exact: true }))
  const password = container.querySelector<HTMLInputElement>('input[name="password"]')
  if (!password) throw new Error('Missing password field')
  await user.type(screen.getByLabelText(/Username/), 'merchant-owner')
  await user.type(password, 'fixture password')
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The username or password is incorrect.',
  )
  expect(screen.queryByText('Synthetic server detail')).toBeNull()
  allowed = true
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(await within(await screen.findByRole('main')).findByText(identity.full_name)).toBeVisible()
  expect(router.state.location.pathname).toBe('/merchant')
})

test('preserves dirty password input after rejection and asks before leaving the form', async () => {
  const identity = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  let submitted = 0
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.put(`${base}/auth/password`, () => {
      submitted++
      return HttpResponse.json(problem('INCORRECT_CURRENT_PASSWORD'), { status: 403 })
    }),
  )
  const router = createMemoryRouter(routes, { initialEntries: ['/admin/account'] })
  const user = userEvent.setup()
  const { container } = render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  expect(await screen.findByRole('heading', { name: 'Account settings' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
  expect(document.documentElement.dataset.theme).toBe('dark')
  const current = container.querySelector<HTMLInputElement>('input[name="current_password"]')
  const next = container.querySelector<HTMLInputElement>('input[name="new_password"]')
  const confirmation = container.querySelector<HTMLInputElement>(
    'input[name="password_confirmation"]',
  )
  if (!current || !next || !confirmation) throw new Error('Missing password fields')
  await user.type(current, 'current password')
  await user.type(next, 'new password')
  await user.type(confirmation, 'new password')
  await user.click(screen.getByRole('button', { name: 'Change password' }))
  await user.click(
    within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Change password' }),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('The current password is incorrect.')
  expect(current).toHaveValue('current password')
  expect(submitted).toBe(1)
  await user.click(within(screen.getByRole('main')).getByRole('link', { name: 'Appearance' }))
  await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' }))
  expect(current).toBeVisible()
  await user.click(within(screen.getByRole('main')).getByRole('link', { name: 'Appearance' }))
  await user.click(
    within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Discard changes' }),
  )
  expect(await screen.findByRole('heading', { name: 'Appearance' })).toBeVisible()
})

test('honors Retry-After before allowing another login and preserves entered values', async () => {
  let count = 0
  server.use(
    http.get(`${base}/auth/me`, () =>
      HttpResponse.json(problem('AUTHENTICATION_REQUIRED'), { status: 401 }),
    ),
    http.post(`${base}/auth/login`, () => {
      count++
      return count === 1
        ? HttpResponse.json(problem('RATE_LIMITED'), {
            status: 429,
            headers: { 'Retry-After': '1' },
          })
        : HttpResponse.json(fixtureIdentity())
    }),
  )
  writePreferences({ ...defaults, language: 'en' })
  const router = createMemoryRouter(routes, { initialEntries: ['/login'] })
  const user = userEvent.setup()
  const { container } = render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  await user.type(await screen.findByLabelText(/Username/), 'admin')
  const password = container.querySelector<HTMLInputElement>('input[name="password"]')
  if (!password) throw new Error('Missing password field')
  await user.type(password, 'fixture password')
  const signIn = screen.getByRole('button', { name: 'Sign in' })
  await user.click(signIn)
  expect(await screen.findByRole('alert')).toHaveTextContent('Try again in')
  expect(signIn).toBeDisabled()
  await user.click(signIn)
  expect(count).toBe(1)
  expect(password).toHaveValue('fixture password')
  await waitFor(() => expect(signIn).toBeEnabled(), { timeout: 2500 })
  await user.click(signIn)
  expect(
    await within(await screen.findByRole('main')).findByText(fixtureIdentity().full_name),
  ).toBeVisible()
  expect(count).toBe(2)
})

test('a scoped guard updates after permission rejection and account caches clear on logout', async () => {
  let grants = ['customers.view']
  const identity = fixtureIdentity('EMPLOYEE', 'worker')
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json({ ...identity, permissions: grants })),
    http.get(`${base}/customers`, () =>
      HttpResponse.json(problem('INSUFFICIENT_PERMISSIONS'), { status: 403 }),
    ),
    http.post(`${base}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
  )

  function Portal() {
    const api = useSession()
    const person = useIdentity()
    const cache = useQueryClient()
    return (
      <>
        <p>{person.full_name}</p>
        <button
          onClick={() => {
            cache.setQueryData(['fixture'], 'previous session data')
            grants = []
            void api.request('/customers').catch(() => {})
          }}
        >
          Check access
        </button>
      </>
    )
  }

  let observedCache: ReturnType<typeof useQueryClient> | undefined
  function Workspace() {
    const api = useSession()
    observedCache = useQueryClient()
    return (
      <>
        <button onClick={() => void api.logout()}>End session</button>
        <SessionGate />
      </>
    )
  }

  function LoginProbe() {
    observedCache = useQueryClient()
    return <p>Signed out</p>
  }

  const router = createMemoryRouter([
    {
      Component: SessionGate,
      children: [
        { path: '/login', Component: LoginProbe },
        {
          Component: Workspace,
          children: [
            {
              element: (
                <RequireAccess
                  roles={['EMPLOYEE']}
                  permissions={['customers.view']}
                  branchId="fixture-branch"
                />
              ),
              children: [{ path: '/', Component: Portal }],
            },
          ],
        },
      ],
    },
  ])
  const user = userEvent.setup()
  render(
    <StrictMode>
      <AuthProvider>
        <SessionApp router={router} />
      </AuthProvider>
    </StrictMode>,
  )
  expect(await screen.findByText(identity.full_name)).toBeVisible()
  const previousCache = observedCache
  await user.click(screen.getByRole('button', { name: 'Check access' }))
  await waitFor(() => expect(screen.queryByText(identity.full_name)).toBeNull())
  expect(previousCache?.getQueryData(['fixture'])).toBe('previous session data')
  await user.click(screen.getByRole('button', { name: 'End session' }))
  expect(await screen.findByText('Signed out')).toBeVisible()
  await waitFor(() => expect(previousCache?.getQueryData(['fixture'])).toBeUndefined())
  expect(observedCache).not.toBe(previousCache)
})
