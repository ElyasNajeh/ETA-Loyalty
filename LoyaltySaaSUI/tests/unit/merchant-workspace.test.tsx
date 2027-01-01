import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw'
import { createMemoryRouter } from 'react-router'
import { afterAll, beforeAll, expect, test } from 'vitest'
import { routes } from '@/app/router'
import { SessionApp } from '@/app/session-app'
import { AuthProvider } from '@/features/auth/provider'
import { defaults, writePreferences } from '@/features/preferences/preferences'
import type { Schema } from '@/features/merchant-workspace/api'
import { fixtureIdentity, problem } from '../fixtures/auth'
import {
  east,
  employeeId,
  fixturePage,
  ownerBranches,
  ownerDashboard,
  ownerEntitlement,
  phaseTwoBranchReport,
  phaseTwoCustomer,
  phaseTwoCustomerReport,
  phaseTwoDetail,
  phaseTwoLoyalty,
  phaseTwoLoyaltyReport,
  phaseTwoTransaction,
  phaseThreeDesign,
  phaseThreeReward,
  phaseTwoWallet,
  west,
} from '../fixtures/merchant-workspace'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1'
const shop = {
  id: ownerEntitlement.merchant_id,
  name: 'Fixture Shop',
  name_en: 'Fixture Shop',
  name_ar: 'المتجر',
  business_type: 'Retail',
  business_type_en: 'Retail',
  business_type_ar: 'تجزئة',
  slug: 'fixture-shop',
  logo: null,
  is_active: true,
  phone: null,
  email: null,
}
const employee: Schema['IdentityResponse'] = {
  ...fixtureIdentity('EMPLOYEE'),
  id: employeeId,
  branch_id: east,
  full_name: 'Fixture Employee',
  username: 'fixture-clerk',
  email: 'fixture-clerk@example.test',
  permissions: [],
}
const secondTrial = { ...ownerBranches[1], status: 'TRIAL' as const }
const url = `${base}/my/employees/${employeeId}`
const dialogMethods = new Map(
  ['showModal', 'close'].map((method) => [
    method,
    Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, method),
  ]),
)

beforeAll(async () => {
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: {
      configurable: true,
      value(this: HTMLDialogElement) {
        this.setAttribute('open', '')
      },
    },
    close: {
      configurable: true,
      value(this: HTMLDialogElement) {
        this.removeAttribute('open')
      },
    },
  })
  await Promise.all([
    import('@/features/merchant-workspace/layout'),
    import('@/features/merchant-workspace/dashboard'),
    import('@/features/merchant-workspace/employee-editor'),
    import('@/features/merchant-workspace/operations'),
  ])
}, 20_000)

afterAll(() => {
  for (const [method, original] of dialogMethods) {
    if (original) Object.defineProperty(HTMLDialogElement.prototype, method, original)
    else Reflect.deleteProperty(HTMLDialogElement.prototype, method)
  }
})

function open(
  path = '/merchant',
  entitlement = ownerEntitlement,
  owner = fixtureIdentity('MERCHANT_OWNER'),
) {
  writePreferences({ ...defaults, language: 'en' }, owner.id)
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(owner)),
    http.get(`${base}/my/merchant`, () => HttpResponse.json(shop)),
    http.get(`${base}/my/merchant/branding`, () =>
      HttpResponse.json({
        merchant: { name: 'Fixture Shop' },
        branch: { name: 'East branch' },
      }),
    ),
    http.get(`${base}/my/merchant/branding/logo`, () => new HttpResponse(null, { status: 404 })),
    http.get(`${base}/my/subscription`, () => HttpResponse.json(entitlement)),
    http.get(`${base}/my/subscription/branches`, ({ request }) => {
      const { searchParams } = new URL(request.url)
      const branchId = searchParams.get('branch_id')
      const candidates =
        searchParams.get('search') === 'East' ? ownerBranches.slice(0, 1) : ownerBranches
      return HttpResponse.json(
        fixturePage(candidates.filter((row) => !branchId || branchId === row.branch_id)),
      )
    }),
    http.get(`${base}/analytics/merchant/dashboard`, ({ request }) => {
      const branchId = new URL(request.url).searchParams.get('branch_id')
      const alerts = ownerBranches.filter((row) => !branchId || branchId === row.branch_id)
      return HttpResponse.json({ ...ownerDashboard, alerts })
    }),
  )
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  return { user: userEvent.setup(), router }
}

test('dashboard recovers from an API failure and sends only valid dates and branch identifiers', async () => {
  const calls: URLSearchParams[] = []
  const { user, router } = open(`/merchant?branch=${east.toUpperCase()}`)
  server.use(
    http.get(`${base}/analytics/merchant/dashboard`, ({ request }) => {
      calls.push(new URL(request.url).searchParams)
      if (calls.length === 1) return new HttpResponse(null, { status: 500 })
      return HttpResponse.json({
        ...ownerDashboard,
        alerts: ownerBranches.slice(0, 1),
        recent_transactions: [
          {
            id: employeeId,
            ...ownerBranches[0],
            customer_name: 'Returning customer',
            transaction_type: 'REVERSAL',
            points_delta: -12,
            created_at: '2026-12-23T12:00:00Z',
          },
        ],
      })
    }),
  )
  await user.click(await screen.findByRole('button', { name: 'Try again' }))
  await user.click(screen.getByRole('link', { name: 'Purchases and transactions' }))
  expect(await screen.findByText('Returning customer')).toBeVisible()
  expect(screen.getByText('Reversal')).toBeVisible()
  await user.selectOptions(screen.getByLabelText('Reporting period'), 'THIS_YEAR')
  await waitFor(() => expect(calls.at(-1)?.get('preset')).toBe('THIS_YEAR'))
  await user.selectOptions(screen.getByLabelText('Reporting period'), 'CUSTOM_RANGE')
  await user.click(screen.getByRole('button', { name: 'Apply dates' }))
  expect(screen.getByRole('alert')).toHaveTextContent('Enter an ordered date range')
  expect(calls.at(-1)?.get('preset')).toBe('THIS_YEAR')
  fireEvent.change(screen.getByLabelText('Start date'), { target: { value: '2026-01-01' } })
  fireEvent.change(screen.getByLabelText('End date'), { target: { value: '2026-01-03' } })
  await user.click(screen.getByRole('button', { name: 'Apply dates' }))
  await waitFor(() => expect(calls.at(-1)?.get('start_date')).toBe('2026-01-01'))
  expect(calls.at(-1)?.get('branch_id')).toBe(east)
  expect(new URLSearchParams(router.state.location.search).get('tab')).toBe('transactions')
  const previous = calls.length
  await user.click(screen.getByRole('link', { name: 'Branches and subscriptions' }))
  expect(await screen.findByRole('region', { name: /subscription alerts/i })).toBeVisible()
  expect(screen.getByLabelText('Reporting period')).toHaveValue('CUSTOM_RANGE')
  expect(calls).toHaveLength(previous)
  await user.click(screen.getByRole('link', { name: 'Loyalty activity' }))
  expect(await screen.findByRole('region', { name: 'Loyalty activity' })).toBeVisible()
  expect(calls).toHaveLength(previous)
  const count = calls.length
  await act(() => router.navigate('/merchant?branch=invalid'))
  expect(await within(screen.getByRole('main')).findByText('Branch unavailable')).toBeVisible()
  expect(screen.queryByText('Returning customer')).toBeNull()
  expect(calls).toHaveLength(count)
})

test('merchant profile updates only owner fields and reflects the branding change across the workspace', async () => {
  const changes: unknown[] = []
  const { user } = open('/merchant/settings?tab=merchant')
  server.use(
    http.patch(`${base}/my/merchant`, async ({ request }) => {
      changes.push(await request.json())
      return HttpResponse.json({
        ...shop,
        name: 'Updated shop',
        name_en: 'Updated shop',
        name_ar: 'متجر محدث',
      })
    }),
  )
  const name = await screen.findByLabelText(/Name in English/)
  expect(screen.queryByLabelText(/Merchant slug/)).toBeNull()
  await user.clear(name)
  await user.type(name, 'Updated shop')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(changes).toEqual([{ name_ar: 'المتجر', name_en: 'Updated shop' }]))
  await waitFor(() =>
    expect(
      screen.getByText('Updated shop', { selector: '.workspace-mobile-brand bdi' }),
    ).toBeVisible(),
  )
})

test('branch and payment views show historical coverage without offering payment administration', async () => {
  const requests: string[] = []
  const { user } = open(`/merchant/subscription?branch=${west}`)
  server.use(
    http.get(`${base}/my/subscription/payments`, ({ request }) => {
      requests.push(request.url)
      return HttpResponse.json(
        fixturePage([
          {
            id: employeeId,
            paid_at: '2025-12-21T00:00:00Z',
            amount: '400.00',
            payment_type: 'NEW_SUBSCRIPTION',
            payment_method: 'CASH',
          },
        ]),
      )
    }),
  )
  expect(await screen.findByText('Expired', { exact: true })).toBeVisible()
  await user.click(screen.getByRole('link', { name: 'Payment history' }))
  expect(await screen.findByText('$400.00')).toBeVisible()
  expect(new URL(requests[0] ?? '').searchParams.get('branch_id')).toBe(west)
  expect(screen.queryByRole('button', { name: /record payment|renew/i })).toBeNull()
})

test('owner branch editing shares the bilingual fields and saves only scoped branch details', async () => {
  const updates: unknown[] = []
  const { user } = open(`/merchant/branches/${east}?branch=${east}`)
  const branch = {
    id: east,
    merchant_id: shop.id,
    is_active: true,
    name: 'East branch',
    name_ar: 'الفرع الشرقي',
    name_en: 'East branch',
    address: 'East Road',
    address_en: 'East Road',
    address_ar: 'الطريق الشرقي',
    phone: null,
    latitude: null,
    longitude: null,
    working_hours: null,
  }
  server.use(
    http.get(`${base}/my/branches/${east}`, () => HttpResponse.json(branch)),
    http.patch(`${base}/my/branches/${east}`, async ({ request }) => {
      updates.push(await request.json())
      return HttpResponse.json({ ...branch, phone: '+12025550183' })
    }),
  )
  const phone = await screen.findByLabelText(/Phone/)
  await waitFor(() => expect(phone).toBeEnabled())
  await user.type(phone, '+12025550183')
  expect(screen.queryByRole('button', { name: /deactivate|create branch/i })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(updates).toEqual([{ phone: '+12025550183' }]))
})

test('employees list debounces search, shows permissions and leaves expired history readable', async () => {
  const filters: URLSearchParams[] = []
  const { user } = open(`/merchant/employees?branch=${west}`, {
    ...ownerEntitlement,
    status: 'EXPIRED',
  })
  server.use(
    http.get(`${base}/my/employees`, ({ request }) => {
      const search = new URL(request.url).searchParams
      filters.push(search)
      return HttpResponse.json(
        fixturePage([
          {
            ...employee,
            branch_id: west,
            branch_name: 'West branch',
            branch_name_ar: null,
            branch_name_en: 'West branch',
            permissions: ['branch.read'],
          },
        ]),
      )
    }),
  )
  await waitFor(() => expect(screen.getByText('Fixture Employee')).toBeVisible())
  expect(screen.getByText('1 permission')).toBeVisible()
  expect(screen.queryByRole('link', { name: 'Add employee' })).toBeNull()
  await user.type(screen.getByRole('searchbox', { name: 'Search employees' }), 'Clerk')
  await waitFor(() => expect(filters.at(-1)?.get('search')).toBe('Clerk'))
  expect(filters.at(-1)?.get('branch_id')).toBe(west)
  expect(filters.at(-1)?.get('page')).toBe('1')
})

test('employee creation requires a branch and sends only the approved create fields', async () => {
  const requests: unknown[] = []
  const { user, router } = open('/merchant/employees/new')
  server.use(
    http.post(`${base}/my/employees`, async ({ request }) => {
      requests.push(await request.json())
      return HttpResponse.json(employee, { status: 201 })
    }),
    http.get(url, () => HttpResponse.json(employee)),
    http.get(`${base}/my/employees/assignable-permissions`, () => HttpResponse.json([])),
  )
  await user.type(await screen.findByLabelText(/Full name/), 'Fixture Employee')
  await user.type(screen.getByLabelText(/Username/), 'fixture-clerk')
  await user.type(screen.getByLabelText(/Email/), 'fixture-clerk@example.test')
  await user.type(
    screen.getByLabelText(/^New password/, { selector: 'input' }),
    'Temporary test password!',
  )
  await user.type(
    screen.getByLabelText(/^Confirm new password/, { selector: 'input' }),
    'Temporary test password!',
  )
  await user.click(screen.getByRole('button', { name: 'Add employee' }))
  expect(requests).toEqual([])
  expect(screen.getByRole('button', { name: /West branch/ })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: /East branch/ }))
  await user.click(screen.getByRole('button', { name: 'Add employee' }))
  await user.click(await screen.findByRole('link', { name: 'View employee' }))
  await waitFor(() =>
    expect(router.state.location.pathname).toBe(`/merchant/employees/${employeeId}`),
  )
  expect(requests).toEqual([
    {
      full_name: 'Fixture Employee',
      username: 'fixture-clerk',
      email: 'fixture-clerk@example.test',
      password: 'Temporary test password!',
      branch_id: east,
    },
  ])
})

test('permission changes, transfers, password resets and deactivation use separately confirmed endpoints', async () => {
  const updates: [string, unknown][] = []
  let current = employee
  const { user } = open(`/merchant/employees/${employeeId}`)
  server.use(
    http.get(url, () => HttpResponse.json(current)),
    http.get(`${base}/my/employees/assignable-permissions`, () =>
      HttpResponse.json([
        { code: 'loyalty.earn', name: 'Internal catalog name', description: null },
        { code: 'branch.read', name: 'View assigned branch', description: null },
      ]),
    ),
    http.get(`${base}/my/subscription/branches`, ({ request }) => {
      const id = new URL(request.url).searchParams.get('branch_id')
      return HttpResponse.json(
        fixturePage(
          [...ownerBranches.slice(0, 1), secondTrial].filter((row) => !id || row.branch_id === id),
        ),
      )
    }),
    http.put(`${url}/:action`, async ({ request, params }) => {
      const data = await request.json()
      updates.push([String(params.action), data])
      if (params.action === 'permissions') current = { ...current, permissions: ['loyalty.earn'] }
      if (params.action === 'branch') current = { ...current, branch_id: west }
      if (params.action === 'status') current = { ...current, is_active: false }
      return params.action === 'password'
        ? new HttpResponse(null, { status: 204 })
        : HttpResponse.json(current)
    }),
  )
  const confirm = async (action: string) => {
    await user.click(screen.getByRole('button', { name: action }))
    await user.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Confirm' }),
    )
  }
  await user.click(await screen.findByRole('checkbox', { name: 'Earn points' }))
  await confirm('Save permissions')
  await waitFor(() =>
    expect(updates[0]).toEqual(['permissions', { permissions: ['loyalty.earn'] }]),
  )
  await user.click(await screen.findByRole('button', { name: 'West branch' }))
  await confirm('Transfer branch')
  await waitFor(() => expect(updates[1]).toEqual(['branch', { branch_id: west }]))
  await user.type(
    screen.getByLabelText(/^New password/, { selector: 'input' }),
    'Updated test password!',
  )
  await user.type(
    screen.getByLabelText(/^Confirm new password/, { selector: 'input' }),
    'Updated test password!',
  )
  await confirm('Reset password')
  await waitFor(() =>
    expect(updates[2]).toEqual([
      'password',
      {
        new_password: 'Updated test password!',
        password_confirmation: 'Updated test password!',
      },
    ]),
  )
  await confirm('Deactivate employee')
  await waitFor(() => expect(updates[3]).toEqual(['status', { is_active: false }]))
  expect(await screen.findByRole('button', { name: /^Activate employee$/ })).toBeEnabled()
})

test('owner registration validates birth dates and retains inputs after a rejected submission', async () => {
  const submissions: unknown[] = []
  const { user } = open(`/merchant?branch=${east}`)
  server.use(
    http.post(`${base}/my/customers`, async ({ request }) => {
      submissions.push(await request.json())
      return submissions.length === 1
        ? HttpResponse.json(problem('CUSTOMER_PHONE_IN_USE'), { status: 409 })
        : HttpResponse.json({ id: employeeId }, { status: 201 })
    }),
  )
  await user.click(await screen.findByRole('button', { name: 'Register customer' }))
  const modal = within(await screen.findByRole('dialog', { name: 'Register customer' }))
  await user.type(modal.getByLabelText(/Full name/), 'Sample customer')
  await user.type(modal.getByLabelText(/Phone/), '+12025550122')
  const birthDate = modal.getByLabelText(/Date of birth/)
  fireEvent.change(birthDate, { target: { value: '2099-01-01' } })
  await user.click(modal.getByRole('button', { name: 'Register customer' }))
  expect(submissions).toEqual([])
  fireEvent.change(birthDate, { target: { value: '2000-02-29' } })
  await user.click(modal.getByRole('button', { name: 'Register customer' }))
  expect(await modal.findByRole('alert')).toBeVisible()
  expect(modal.getByLabelText(/Full name/)).toHaveValue('Sample customer')
  await user.click(modal.getByRole('button', { name: 'Register customer' }))
  await waitFor(() =>
    expect(screen.queryByRole('dialog', { name: 'Register customer' })).toBeNull(),
  )
  expect(submissions[1]).toEqual({
    full_name: 'Sample customer',
    phone: '+12025550122',
    date_of_birth: '2000-02-29',
    registration_branch_id: east,
  })
})

test('earning retries the same authorized preview and idempotency key after an uncertain response', async () => {
  const code = 'a'.repeat(32)
  const customer = { id: employeeId, full_name: 'Loyalty customer' }
  const attempts: unknown[] = []
  const { user } = open(`/merchant?branch=${east}`)
  server.use(
    http.post(`${base}/my/loyalty/customer-lookup`, async ({ request }) => {
      expect(await request.json()).toEqual({ loyalty_code: code })
      return HttpResponse.json(customer)
    }),
    http.get(`${base}/my/loyalty/settings`, () =>
      HttpResponse.json({ earning_mode: 'PURCHASE_BASED', currency: 'ILS' }),
    ),
    http.post(`${base}/my/loyalty/earn/preview`, async ({ request }) => {
      expect(await request.json()).toEqual({
        customer_id: customer.id,
        branch_id: east,
        purchase_amount: '48.42',
      })
      return HttpResponse.json({
        customer,
        branch_id: east,
        balance_before: '9007199254740992',
        calculated_points: 4,
        balance_after: '9007199254740996',
        settings_version: 3,
      })
    }),
    http.post(`${base}/my/loyalty/transactions`, async ({ request }) => {
      attempts.push(await request.json())
      return attempts.length === 1
        ? HttpResponse.error()
        : HttpResponse.json({ id: employeeId }, { status: 201 })
    }),
  )
  await user.click(await screen.findByRole('button', { name: 'Earn points' }))
  const modal = within(await screen.findByRole('dialog', { name: 'Earn points' }))
  await user.click(modal.getByRole('button', { name: 'Use camera' }))
  expect(await modal.findByText(/Camera access is unavailable/)).toBeVisible()
  await user.type(modal.getByLabelText(/Customer card code/), code)
  await user.click(modal.getByRole('button', { name: 'Find customer' }))
  await user.type(await modal.findByLabelText(/Purchase amount/), '48.42')
  await user.click(modal.getByRole('button', { name: 'Preview' }))
  await user.click(await modal.findByRole('button', { name: 'Confirm' }))
  expect(await modal.findByRole('alert')).toBeVisible()
  expect(modal.queryByRole('button', { name: 'Back to preview' })).toBeNull()
  await user.click(modal.getByRole('button', { name: 'Confirm' }))
  await waitFor(() => expect(attempts).toHaveLength(2))
  expect(attempts[1]).toEqual(attempts[0])
  expect(attempts[0]).toEqual(
    expect.objectContaining({
      expected_balance_before: '9007199254740992',
      settings_version: 3,
      idempotency_key: expect.stringMatching(/^[0-9a-f-]{36}$/),
    }),
  )
})

test('redemption uses the server’s eligibility, reward revision and balance revision', async () => {
  const code = 'b'.repeat(32)
  const customer = { id: employeeId, full_name: 'Loyalty customer' }
  const reward = {
    id: west,
    name: 'Test gift',
    name_en: 'Test gift',
    name_ar: 'هدية',
    points_required: 5,
    eligible: true,
  }
  const disabledReward = { ...reward, id: east, name_en: 'Unavailable gift', eligible: false }
  const revision = '2026-12-24T12:00:00Z'
  const balance = 'a'.repeat(64)
  const attempts: unknown[] = []
  const { user } = open(`/merchant?branch=${east}`)
  server.use(
    http.post(`${base}/my/loyalty/customer-lookup`, () => HttpResponse.json(customer)),
    http.post(`${base}/my/rewards/redemptions/preview`, async ({ request }) => {
      const data = (await request.json()) as { reward_id?: string }
      return HttpResponse.json({
        customer,
        redeemable_balance: 11,
        rewards: fixturePage([reward, disabledReward]),
        selected_reward: data.reward_id ? reward : null,
        expected_remaining_balance: 6,
        settings_version: 2,
        reward_revision: revision,
        balance_revision: balance,
      })
    }),
    http.post(`${base}/my/rewards/redemptions`, async ({ request }) => {
      attempts.push(await request.json())
      return HttpResponse.json({ id: employeeId }, { status: 201 })
    }),
  )
  await user.click(await screen.findByRole('button', { name: 'Redeem points' }))
  const modal = within(await screen.findByRole('dialog', { name: 'Redeem points' }))
  await user.type(modal.getByLabelText(/Customer card code/), code)
  await user.click(modal.getByRole('button', { name: 'Find customer' }))
  expect(await modal.findByRole('button', { name: /Unavailable gift/ })).toBeDisabled()
  await user.click(modal.getByRole('button', { name: /Test gift/ }))
  expect(await modal.findByText('Balance after confirmation: 6 points')).toBeVisible()
  await user.click(modal.getByRole('button', { name: 'Confirm' }))
  await waitFor(() =>
    expect(attempts[0]).toEqual(
      expect.objectContaining({
        reward_id: reward.id,
        branch_id: east,
        settings_version: 2,
        reward_revision: revision,
        balance_revision: balance,
      }),
    ),
  )
})

function phaseTwoReports() {
  server.use(
    http.get(`${base}/analytics/merchant/customers`, () =>
      HttpResponse.json(phaseTwoCustomerReport),
    ),
    http.get(`${base}/analytics/merchant/loyalty`, () => HttpResponse.json(phaseTwoLoyaltyReport)),
    http.get(`${base}/analytics/merchant/branches`, () => HttpResponse.json(phaseTwoBranchReport)),
  )
}

test('customer listing preserves the exact balance and URL state through details and recovery', async () => {
  phaseTwoReports()
  const requests: string[] = []
  let issueCount = 0
  server.use(
    http.get(`${base}/my/customers/${phaseTwoCustomer.id}/wallet`, () =>
      HttpResponse.json(phaseTwoWallet),
    ),
    http.get(`${base}/my/customers`, ({ request }) => {
      requests.push(new URL(request.url).search)
      return HttpResponse.json({
        ...fixturePage(
          [
            {
              ...phaseTwoCustomer,
              voucher_balance: { amount: '10', currency: 'ILS', branch_id: east },
            },
          ],
          10,
        ),
        total: 25,
        total_pages: 3,
      })
    }),
    http.get(`${base}/my/customers/${phaseTwoCustomer.id}`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('include_history')).toBe('false')
      return HttpResponse.json(phaseTwoDetail)
    }),
    http.post(`${base}/my/customers/${phaseTwoCustomer.id}/recovery-links`, async ({ request }) => {
      expect(await request.json()).toEqual({ identity_verified: true })
      issueCount++
      return HttpResponse.json(
        {
          recovery_url: 'https://example.test/recover#token=disposable',
          qr_code_data_uri: 'data:image/png;base64,VEVTVA==',
          expires_at: '2026-12-27T12:00:00Z',
        },
        { status: 201 },
      )
    }),
  )
  const { user, router } = open(
    `/merchant/customers?branch=${east}&search=Loyalty&sort_by=points_balance&page_size=10&page=2`,
  )
  await screen.findByRole('link', { name: 'View customer' })
  expect(requests[0]).toContain(`registration_branch_id=${east}`)
  expect(requests[0]).toContain('page=2')
  expect(screen.getAllByText('9,007,199,254,740,995').length).toBeGreaterThan(0)
  expect(screen.getByText(/Available shopping voucher/)).toBeVisible()
  const name = screen.getByRole('link', { name: phaseTwoCustomer.full_name })
  expect(name).toHaveAttribute(
    'href',
    screen.getByRole('link', { name: 'View customer' }).getAttribute('href'),
  )
  await user.click(name)
  await user.click(await screen.findByRole('link', { name: 'Points & Balances' }))
  expect(await screen.findByText('Balances by earning branch')).toBeVisible()
  await user.click(
    within(screen.getByRole('navigation', { name: 'View customer' })).getByRole('link', {
      name: 'Loyalty Card',
    }),
  )
  expect(await screen.findByText('Device registration reported')).toBeVisible()
  expect(screen.getByText('Provisioned by Google')).toBeVisible()
  await user.click(await screen.findByRole('button', { name: 'Recover card access' }))
  const modal = within(await screen.findByRole('dialog'))
  const issue = await modal.findByRole('button', { name: 'Create one-time link' })
  expect(issue).toBeDisabled()
  await user.click(modal.getByRole('checkbox'))
  await user.dblClick(issue)
  expect(await modal.findByText(/link can be used once/)).toBeVisible()
  expect(modal.getByRole('textbox', { name: 'Private recovery link' })).toHaveValue(
    'https://example.test/recover#token=disposable',
  )
  expect(modal.getByRole('img', { name: /scan this qr code/i })).toHaveAttribute(
    'src',
    'data:image/png;base64,VEVTVA==',
  )
  expect(issueCount).toBe(1)
  await user.click(modal.getByRole('button', { name: 'Copy private recovery link' }))
  await user.click(modal.getByRole('button', { name: 'Close' }))
  await user.click(screen.getByRole('link', { name: 'Back to customers' }))
  await screen.findByRole('link', { name: 'View customer' })
  expect(new URLSearchParams(router.state.location.search).get('page')).toBe('2')
  expect(new URLSearchParams(router.state.location.search).get('search')).toBe('Loyalty')
  const search = screen.getByRole('searchbox', { name: 'Search name or phone' })
  await user.clear(search)
  await user.type(search, 'Member')
  await waitFor(() => expect(requests.at(-1)).toContain('search=Member'))
  expect(requests.at(-1)).toContain('page=1')
  await user.click(screen.getByRole('link', { name: 'Clear filters' }))
  expect(new URLSearchParams(router.state.location.search).get('branch')).toBe(east)
})

test('customer phone editing keeps the form on conflict and saves the selected calling code', async () => {
  let phone = phaseTwoDetail.phone
  const updates: unknown[] = []
  server.use(
    http.get(`${base}/my/customers/${phaseTwoCustomer.id}`, () =>
      HttpResponse.json({ ...phaseTwoDetail, phone, date_of_birth: null }),
    ),
    http.patch(`${base}/my/customers/${phaseTwoCustomer.id}`, async ({ request }) => {
      updates.push(await request.json())
      if (updates.length === 1) return HttpResponse.json({ code: 'CONFLICT' }, { status: 409 })
      phone = '+972502345678'
      return HttpResponse.json({ ...phaseTwoCustomer, phone })
    }),
  )

  const { user } = open(`/merchant/customers/${phaseTwoCustomer.id}`)
  expect(await screen.findByText('Not provided')).toBeVisible()
  const edit = await screen.findByRole('button', { name: 'Edit phone number' })
  await user.click(edit)
  const country = await screen.findByLabelText('Calling code for local numbers')
  const input = screen.getByRole('textbox', { name: /phone/i })
  await user.selectOptions(country, 'IL')
  await user.clear(input)
  await user.type(input, '٠٥٠ ٢٣٤ ٥٦٧٨')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/conflict/)
  expect(input).toHaveValue('٠٥٠ ٢٣٤ ٥٦٧٨')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByText('+972502345678')).toBeVisible()
  expect(updates).toEqual([{ phone }, { phone }])
})

test('transaction reference, type and actor use server filtering and read-only details', async () => {
  const requests: URLSearchParams[] = []
  const finishObsolete = Promise.withResolvers<void>()
  let obsoleteSignal: AbortSignal | undefined
  server.use(
    http.get(`${base}/my/loyalty/transactions`, async ({ request }) => {
      const params = new URL(request.url).searchParams
      requests.push(params)
      if (params.get('customer_search') === 'obsolete') {
        obsoleteSignal = request.signal
        await finishObsolete.promise
      }
      return HttpResponse.json({
        ...fixturePage([phaseTwoTransaction]),
        summary: { earned_points: 60, redeemed_points: 10, net_points: 50 },
      })
    }),
  )
  const { user } = open(`/merchant/transactions?branch=${west}&actor=Fixture&type=REDEEM`)
  expect(await screen.findByRole('heading', { name: 'Transactions' })).toBeVisible()
  expect(await screen.findByRole('button', { name: 'Earn points' })).toBeDisabled()
  expect((await screen.findAllByText('Fixture Employee')).length).toBeGreaterThan(0)
  expect(requests[0]?.get('actor_search')).toBe('Fixture')
  expect(requests[0]?.get('branch_id')).toBe(west)
  expect(requests[0]?.get('transaction_type')).toBe('REDEEM')
  await user.click(screen.getByRole('button', { name: 'View details' }))
  const dialog = within(await screen.findByRole('dialog'))
  expect(dialog.getByText('9,007,199,254,741,005')).toBeVisible()
  await user.click(dialog.getByRole('button', { name: 'Close' }))
  const search = screen.getByRole('searchbox', { name: 'Search by customer name' })
  try {
    await user.type(search, 'obsolete')
    await waitFor(() => expect(obsoleteSignal).toBeDefined())
    await user.clear(search)
    await user.type(search, 'loya')
    await waitFor(() => expect(requests.at(-1)?.get('customer_search')).toBe('loya'))
    expect(obsoleteSignal?.aborted).toBe(true)
  } finally {
    finishObsolete.resolve()
  }
  const advanced = screen.getByRole('button', { name: /Advanced filters/i })
  expect(screen.queryByLabelText('Search by transaction reference')).toBeNull()
  await user.click(advanced)
  const filters = within(await screen.findByRole('dialog'))
  expect(filters.getByLabelText('Search staff name or username')).toHaveValue('Fixture')
  await user.type(filters.getByLabelText('Search by transaction reference'), '3a9e')
  expect(requests.every((params) => !params.has('search'))).toBe(true)
  await user.click(filters.getByRole('button', { name: 'Apply filters' }))
  await waitFor(() => expect(requests.at(-1)?.get('search')).toBe('3a9e'))
  expect(requests.at(-1)?.get('customer_search')).toBe('loya')
  await user.click(screen.getByRole('button', { name: 'Reset filters' }))
  await waitFor(() => expect(requests.at(-1)?.has('actor_search')).toBe(false))
  expect(requests.at(-1)?.has('customer_search')).toBe(false)
  expect(requests.at(-1)?.has('search')).toBe(false)
})

test('QR actions require an eligible explicit branch and provide the issued PNG and URL', async () => {
  const calls: string[] = []
  const registrationUrl = `https://example.test/enroll/${'a'.repeat(32)}`
  server.use(
    http.get(`${base}/my/branches/:branchId/registration`, ({ params }) => {
      calls.push(String(params.branchId))
      return HttpResponse.json({
        url: registrationUrl,
        qr_code_data_uri: 'data:image/png;base64,AAAA',
      })
    }),
  )
  const { user, router } = open()
  expect(await screen.findByRole('button', { name: 'Registration QR' })).toBeDisabled()
  await act(() => router.navigate(`/merchant?branch=${east}`))
  const qr = await screen.findByRole('button', { name: 'Registration QR' })
  await waitFor(() => expect(qr).toBeEnabled())
  await user.click(qr)
  const dialog = within(await screen.findByRole('dialog'))
  expect(await dialog.findByRole('img', { name: 'Registration QR' })).toHaveAttribute(
    'src',
    'data:image/png;base64,AAAA',
  )
  expect(dialog.getByRole('link', { name: 'Download PNG' })).toHaveAttribute(
    'download',
    'registration-qr.png',
  )
  expect(dialog.getByText('East branch')).toBeVisible()
  await user.click(dialog.getByRole('button', { name: 'Copy registration link' }))
  expect(await navigator.clipboard.readText()).toBe(registrationUrl)
  await user.click(dialog.getByRole('button', { name: 'Large QR display' }))
  expect(dialog.getByRole('button', { name: 'Large QR display' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await user.click(dialog.getByRole('button', { name: 'Close' }))
  await act(() => router.navigate(`/merchant?branch=${west}`))
  expect(await screen.findByRole('button', { name: 'Registration QR' })).toBeDisabled()
  expect(calls).toEqual([east])
})

test('loyalty tabs protect drafts and PATCH only the independently saved fields', async () => {
  const payloads: unknown[] = []
  let settings = phaseTwoLoyalty
  server.use(
    http.get(`${base}/my/loyalty/settings`, () => HttpResponse.json(settings)),
    http.patch(`${base}/my/loyalty/settings`, async ({ request }) => {
      const patch: Partial<Schema['SettingsResponse']> = (await request.json()) as Partial<
        Schema['SettingsResponse']
      >
      payloads.push(patch)
      settings = { ...settings, ...patch, version: settings.version + 1 }
      return HttpResponse.json(settings)
    }),
  )
  const { user, router } = open('/merchant/loyalty')
  const currency = await screen.findByLabelText(/Purchase currency/)
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
  await user.clear(currency)
  await user.type(currency, 'USD')
  await user.tab()
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(payloads).toEqual([{ currency: 'USD' }]))
  expect(await screen.findByText('Loyalty settings saved.')).toBeVisible()
  await user.click(screen.getByRole('link', { name: 'Earning Rules' }))
  await waitFor(() => expect(router.state.location.search).toBe('?tab=earning'))
  const points = await screen.findByLabelText(/Points per rule/)
  await user.clear(points)
  await user.type(points, '6')
  expect(screen.getByText(/earns 6 points/)).toBeVisible()
  await user.click(screen.getByRole('link', { name: 'Cross-Branch Redemption' }))
  const discard = within(await screen.findByRole('alertdialog'))
  await user.click(discard.getByRole('button', { name: 'Discard changes' }))
  await user.click(await screen.findByRole('checkbox', { name: 'Allow cross-branch redemption' }))
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Save changes' }),
  )
  await waitFor(() =>
    expect(payloads).toEqual([{ currency: 'USD' }, { allow_cross_branch_redemption: false }]),
  )
  await user.click(screen.getByRole('link', { name: 'Earning Rules' }))
  expect(await screen.findByLabelText(/Points per rule/)).toHaveValue('2')
})

test('analytics shares the selected branch and date period across independent reports', async () => {
  phaseTwoReports()
  const requested: URLSearchParams[] = []
  server.use(
    http.get(`${base}/analytics/merchant/branches`, ({ request }) => {
      requested.push(new URL(request.url).searchParams)
      return HttpResponse.json(phaseTwoBranchReport)
    }),
  )
  const { user } = open(`/merchant/analytics?branch=${east}&preset=LAST_7_DAYS`)
  expect(await screen.findByRole('heading', { name: 'Branch performance' })).toBeVisible()
  expect(await screen.findByText('Repeat customers', { exact: true })).toBeVisible()
  expect((await screen.findAllByText('East branch')).length).toBeGreaterThan(0)
  expect(requested[0]?.get('branch_id')).toBe(east)
  expect(requested[0]?.get('preset')).toBe('LAST_7_DAYS')
  await user.selectOptions(screen.getByLabelText('Reporting period'), 'TODAY')
  await waitFor(() => expect(requested.at(-1)?.get('preset')).toBe('TODAY'))
  await user.selectOptions(screen.getByLabelText('Sort by'), 'earned_points')
  await waitFor(() => expect(requested.at(-1)?.get('sort_by')).toBe('earned_points'))
})

test('owner settings keep dirty account edits when a tab change is cancelled', async () => {
  const { user, router } = open('/merchant/account/appearance')
  await waitFor(() => expect(router.state.location.pathname).toBe('/merchant/settings'))
  const settings = within(await screen.findByRole('navigation', { name: 'Settings' }))
  expect(settings.getAllByRole('link')).toHaveLength(3)
  expect(settings.getByRole('link', { name: 'Appearance' })).toHaveAttribute('aria-current', 'page')
  await user.click(settings.getByRole('link', { name: 'Account Settings' }))
  await user.click(await screen.findByRole('button', { name: 'Edit account information' }))
  const name = await screen.findByLabelText(/Full name/)
  await user.clear(name)
  await user.type(name, 'Unsaved Merchant Owner Name')
  await user.click(settings.getByRole('link', { name: 'Merchant Settings' }))
  const confirmation = within(await screen.findByRole('alertdialog'))
  await user.click(confirmation.getByRole('button', { name: 'Cancel' }))
  expect(name).toHaveValue('Unsaved Merchant Owner Name')
  expect(settings.getByRole('link', { name: 'Account Settings' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await user.click(settings.getByRole('link', { name: 'Merchant Settings' }))
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Discard changes' }),
  )
  expect(await screen.findByLabelText(/Name in English/)).toBeVisible()
})

test('recovery handles a late coverage rejection and keeps the existing customer account visible', async () => {
  let calls = 0
  server.use(
    http.get(`${base}/my/customers/${phaseTwoCustomer.id}/wallet`, () =>
      HttpResponse.json(problem('SERVICE_UNAVAILABLE'), { status: 503 }),
    ),
    http.get(`${base}/my/customers/${phaseTwoCustomer.id}`, () =>
      HttpResponse.json(phaseTwoDetail),
    ),
    http.post(`${base}/my/customers/${phaseTwoCustomer.id}/recovery-links`, () => {
      calls++
      return HttpResponse.json(problem('SUBSCRIPTION_EXPIRED'), { status: 403 })
    }),
  )
  const { user } = open(`/merchant/customers/${phaseTwoCustomer.id}?tab=card`)
  await user.click(await screen.findByRole('button', { name: 'Recover card access' }))
  const modal = within(await screen.findByRole('dialog'))
  await user.click(await modal.findByRole('checkbox', { name: /verified this customer/i }))
  await user.click(modal.getByRole('button', { name: 'Create one-time link' }))
  expect(await modal.findByRole('alert')).toBeVisible()
  expect(
    modal.queryByRole('button', { name: 'Copy private recovery link' }),
  ).not.toBeInTheDocument()
  expect(calls).toBe(1)
  await user.click(modal.getByRole('button', { name: 'Close' }))
  expect(screen.getByRole('heading', { name: 'Loyalty Member' })).toBeVisible()
})

test('a pasted invalid transaction reference cannot fetch unfiltered results', async () => {
  let requests = 0
  server.use(
    http.get(`${base}/my/loyalty/transactions`, () => {
      requests++
      return HttpResponse.json({
        ...fixturePage([]),
        summary: { earned_points: 0, redeemed_points: 0, net_points: 0 },
      })
    }),
  )
  const { user } = open('/merchant/transactions?search=https%3A%2F%2Fexample.test')
  expect(await screen.findByRole('alert')).toHaveTextContent(/Enter a complete reference/)
  expect(requests).toBe(0)
  await user.click(screen.getByRole('button', { name: 'Reset filters' }))
  await waitFor(() => expect(requests).toBe(1))
  expect(await screen.findByText(/No records/)).toBeVisible()
})

test('program configuration remains readable during an expired subscription', async () => {
  let writes = 0
  server.use(
    http.get(`${base}/my/loyalty/settings`, () => HttpResponse.json(phaseTwoLoyalty)),
    http.patch(`${base}/my/loyalty/settings`, () => {
      writes++
      return HttpResponse.json(phaseTwoLoyalty)
    }),
  )
  const { user } = open(`/merchant/loyalty?branch=${west}&tab=crossBranch`, {
    ...ownerEntitlement,
    status: 'EXPIRED',
  })
  expect(
    await screen.findByRole('checkbox', { name: 'Allow cross-branch redemption' }),
  ).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
  await user.click(screen.getByRole('link', { name: 'Earning Rules' }))
  expect(await screen.findByRole('heading', { name: 'Earning Rules' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
  expect(writes).toBe(0)
})

test.each(['MANUAL', 'VISIT_BASED'] as const)(
  'earning in %s mode requires a purchase when the configured minimum is positive',
  async (mode) => {
    const sent: unknown[] = []
    server.use(
      http.get(`${base}/my/customers/${phaseTwoCustomer.id}`, () =>
        HttpResponse.json(phaseTwoDetail),
      ),
      http.get(`${base}/my/loyalty/settings`, () =>
        HttpResponse.json({
          ...phaseTwoLoyalty,
          earning_mode: mode,
          minimum_purchase_amount: '5.0100',
        }),
      ),
      http.post(`${base}/my/loyalty/earn/preview`, async ({ request }) => {
        sent.push(await request.json())
        return HttpResponse.json({
          branch_id: east,
          customer: { id: phaseTwoCustomer.id, full_name: phaseTwoCustomer.full_name },
          balance_before: 0,
          calculated_points: 2,
          balance_after: 2,
          purchase_amount: '5.0101',
          currency: 'ILS',
          settings_version: 5,
        })
      }),
    )
    const { user } = open(`/merchant/customers/${phaseTwoCustomer.id}?branch=${east}`)
    const earn = await screen.findByRole('button', { name: 'Earn points' })
    await waitFor(() => expect(earn).toBeEnabled())
    await user.click(earn)
    const modal = within(await screen.findByRole('dialog'))
    const purchase = await modal.findByLabelText(/Purchase amount/)
    if (mode === 'MANUAL') await user.type(modal.getByLabelText(/Points/), '2')
    else expect(modal.queryByLabelText(/Points/)).not.toBeInTheDocument()
    await user.click(modal.getByRole('button', { name: 'Preview' }))
    expect(await modal.findByRole('alert')).toHaveTextContent(/up to four decimal places/)
    expect(sent).toHaveLength(0)
    await user.type(purchase, '5.0101')
    await user.click(modal.getByRole('button', { name: 'Preview' }))
    expect(await modal.findByText(/Points to earn/)).toBeVisible()
    expect(sent).toEqual([
      {
        customer_id: phaseTwoCustomer.id,
        branch_id: east,
        purchase_amount: '5.0101',
        ...(mode === 'MANUAL' && { manual_points: 2 }),
      },
    ])
    await user.click(modal.getByRole('button', { name: 'Back to preview' }))
    expect(await modal.findByLabelText(/Purchase amount/)).toHaveValue('5.0101')
  },
)

test('reward creation validates both languages, previews the price, saves once, and returns to the selected view', async () => {
  const path = `/merchant/rewards/new?view=cards&branch=${east}&search=coffee`
  const payloads: unknown[] = []
  const { user, router } = open(path)
  server.use(
    http.post(`${base}/my/rewards`, async ({ request }) => {
      payloads.push(await request.json())
      return HttpResponse.json(phaseThreeReward, { status: 201 })
    }),
    http.get(`${base}/my/rewards`, () => HttpResponse.json(fixturePage([phaseThreeReward]))),
    http.get(`${base}/analytics/merchant/loyalty`, () =>
      HttpResponse.json({
        ...phaseTwoLoyaltyReport,
        reward_count: 1,
        active_reward_count: 1,
      }),
    ),
  )
  await user.click(await screen.findByRole('button', { name: 'Save changes' }))
  expect(await screen.findAllByText('Enter a reward name.')).toHaveLength(2)
  expect(payloads).toHaveLength(0)
  await user.type(screen.getByLabelText('Name in Arabic', { exact: false }), 'قهوة مجانية')
  await user.type(screen.getByLabelText('Name in English', { exact: false }), 'Free coffee')
  await user.type(screen.getByLabelText('Required points', { exact: false }), '9')
  expect(within(screen.getByRole('article')).getByText('Free coffee')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/merchant/rewards'))
  expect(router.state.location.search).toContain('view=cards')
  expect(router.state.location.search).toContain('search=coffee')
  expect(payloads).toEqual([
    expect.objectContaining({
      reward_type: 'FREE_ITEM',
      points_required: '9',
      name_en: 'Free coffee',
    }),
  ])
  await waitFor(() => expect(screen.getByRole('heading', { name: 'Free coffee' })).toBeVisible())
})

test('card design previews unsaved text, blocks a tab change, and writes only the selected branch', async () => {
  const { user, router } = open(`/merchant/card?branch=${east}`)
  const endpoint = `${base}/my/branches/${east}/card-design`
  const payloads: unknown[] = []
  server.use(
    http.get(endpoint, () => HttpResponse.json(phaseThreeDesign)),
    http.put(endpoint, async ({ request }) => {
      const form = await request.formData()
      const changes = JSON.parse(String(form.get('data')))
      payloads.push(changes)
      return HttpResponse.json({
        ...phaseThreeDesign,
        ...changes,
        card_title: changes.card_title_en,
        customized: true,
      })
    }),
  )
  const title = await screen.findByLabelText('Card title in English')
  await user.clear(title)
  await user.type(title, 'East Card')
  expect(screen.getAllByText('East Card')).toHaveLength(2)
  expect(payloads).toHaveLength(0)
  await user.click(screen.getByRole('link', { name: 'Google Wallet' }))
  expect(await screen.findByRole('alertdialog')).toBeVisible()
  await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' }))
  expect(router.state.location.search).not.toContain('tab=google')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByText(/Branch card design saved/)).toBeVisible()
  expect(payloads).toEqual([
    expect.objectContaining({ card_title_en: 'East Card', background_color: '#1E3A5F' }),
  ])
  expect(title).toHaveValue('East Card')
})

test('stamp design saves the chosen icon and advanced artwork for the selected branch', async () => {
  const { user } = open(`/merchant/card?branch=${east}`)
  const endpoint = `${base}/my/branches/${east}/card-design`
  const design = { ...phaseThreeDesign, program_type: 'STAMPS', stamp_threshold: 8 }
  server.use(
    http.get(endpoint, () => HttpResponse.json(design)),
    http.put(endpoint, async ({ request }) => {
      const data = JSON.parse(String((await request.formData()).get('data')))
      expect(data.stamp_style).toMatchObject({
        icons: ['coffee'],
        visible_positions: 8,
        layout: 'two_rows',
        shape: 'rounded_square',
        icon_size_percent: 75,
      })
      return HttpResponse.json({ ...design, ...data, customized: true })
    }),
  )
  const positions = await screen.findByLabelText('Visible stamp positions')
  await user.selectOptions(positions, '8')
  const coffee = screen.getByRole('button', { name: 'Coffee' })
  await user.click(coffee)
  await user.click(screen.getByRole('button', { name: 'Stamp' }))
  expect(coffee).toHaveAttribute('aria-pressed', 'true')
  await user.click(screen.getByText('Advanced appearance'))
  await user.selectOptions(screen.getByLabelText('Layout'), 'two_rows')
  await user.selectOptions(screen.getByLabelText('Shape'), 'rounded_square')
  fireEvent.change(screen.getByRole('slider', { name: /Icon size/ }), {
    target: { value: '75' },
  })
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByText(/Branch card design saved/)).toBeVisible()
  expect(positions).toHaveValue('8')
})

test('Google retry confirmation uses the job branch and refreshes the authoritative status', async () => {
  const { user } = open(`/merchant/card?branch=${east}&tab=google`)
  const job = '804771fe-6bf4-4c34-8a79-f4b5761a1006'
  const attempts: string[] = []
  server.use(
    http.get(`${base}/my/wallet/summary`, () =>
      HttpResponse.json({
        available: true,
        records: 0,
        device_reports: 0,
        pending: attempts.length,
        completed: 0,
        failed: 1,
        google_save_links: 0,
        approved_classes: 0,
        classes: 1,
      }),
    ),
    http.get(`${base}/my/wallet/records`, () => HttpResponse.json(fixturePage([]))),
    http.get(`${base}/my/wallet/google/jobs`, () =>
      HttpResponse.json(
        fixturePage([
          {
            id: job,
            branch_id: east,
            branch_name: 'East branch',
            kind: 'CLASS_SYNC',
            status: 'FAILED',
            updated_at: phaseThreeDesign.updated_at,
            can_retry: !attempts.length,
          },
        ]),
      ),
    ),
    http.post(`${base}/my/wallet/google/jobs/${job}/retry`, ({ request }) => {
      attempts.push(new URL(request.url).searchParams.get('branch_id') ?? '')
      return new HttpResponse(null, { status: 204 })
    }),
  )
  expect(await screen.findByText(/must approve the assigned class/)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Google update jobs' }))
  await user.click(await screen.findByRole('button', { name: 'Retry update' }))
  expect(attempts).toHaveLength(0)
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Retry update' }),
  )
  expect(await screen.findByText('Wallet update queued.')).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Retry update' })).toBeNull())
  expect(attempts).toEqual([east])
})

test('editing a legacy reward preserves untranslated text and submits only the cost change', async () => {
  const reward = {
    ...phaseThreeReward,
    name_ar: null,
    name_en: null,
    description_ar: null,
    description_en: null,
  }
  const endpoint = `${base}/my/rewards/${reward.id}`
  const changes: unknown[] = []
  const { user, router } = open(`/merchant/rewards/${reward.id}?branch=${east}`)
  server.use(
    http.get(endpoint, () => HttpResponse.json(reward)),
    http.patch(endpoint, async ({ request }) => {
      changes.push(await request.json())
      return HttpResponse.json({ ...reward, points_required: 10 })
    }),
    http.get(`${base}/my/rewards`, () => HttpResponse.json(fixturePage([reward]))),
    http.get(`${base}/analytics/merchant/loyalty`, () => HttpResponse.json(phaseTwoLoyaltyReport)),
  )
  const cost = await screen.findByLabelText(/Required points/)
  await user.clear(cost)
  await user.type(cost, '10')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/merchant/rewards'))
  expect(changes).toEqual([{ points_required: '10' }])
})

test('quantity mode examples use the cap and request confirmation before changing the rules', async () => {
  const { user } = open('/merchant/loyalty?tab=earning')
  const updated: unknown[] = []
  const settings = { ...phaseTwoLoyalty, points_per_rule: 5, maximum_points_per_transaction: 12 }
  server.use(
    http.get(`${base}/my/loyalty/settings`, () => HttpResponse.json(settings)),
    http.patch(`${base}/my/loyalty/settings`, async ({ request }) => {
      updated.push(await request.json())
      return HttpResponse.json({
        ...settings,
        earning_mode: 'QUANTITY_BASED',
        version: settings.version + 1,
      })
    }),
  )
  await user.selectOptions(await screen.findByLabelText(/Earning method/), 'QUANTITY_BASED')
  expect(screen.getByText(/3 qualifying units earn 12 points/)).toBeVisible()
  expect(screen.queryByLabelText(/Purchase amount per rule/)).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(updated).toHaveLength(0)
  const dialog = await screen.findByRole('alertdialog')
  expect(within(dialog).getByText(/Customers keep their balances/)).toBeVisible()
  await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByText('Loyalty settings saved.')).toBeVisible()
  expect(updated).toEqual([{ earning_mode: 'QUANTITY_BASED' }])
})

test('expired owners can open rewards and view wallet history while mutations stay unavailable', async () => {
  const { user } = open(`/merchant/rewards?branch=${west}`, {
    ...ownerEntitlement,
    status: 'EXPIRED',
  })
  server.use(
    http.get(`${base}/my/rewards`, () => HttpResponse.json(fixturePage([phaseThreeReward]))),
    http.get(`${base}/analytics/merchant/loyalty`, () => HttpResponse.json(phaseTwoLoyaltyReport)),
    http.get(`${base}/my/rewards/${phaseThreeReward.id}`, () =>
      HttpResponse.json(phaseThreeReward),
    ),
  )
  await user.click(await screen.findByRole('link', { name: 'View details' }))
  expect(await screen.findByText(/An active subscription is required/)).toBeVisible()
  expect(screen.getByLabelText(/Required points/)).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
})

test('reward table filters stay on the server and status changes invalidate the catalog', async () => {
  const { user, router } = open(`/merchant/rewards?branch=${east}`)
  const params: URLSearchParams[] = []
  const writes: unknown[] = []
  server.use(
    http.get(`${base}/my/rewards`, ({ request }) => {
      params.push(new URL(request.url).searchParams)
      return HttpResponse.json(fixturePage([{ ...phaseThreeReward, is_active: !writes.length }]))
    }),
    http.get(`${base}/analytics/merchant/loyalty`, () => HttpResponse.json(phaseTwoLoyaltyReport)),
    http.patch(`${base}/my/rewards/${phaseThreeReward.id}`, async ({ request }) => {
      writes.push(await request.json())
      return HttpResponse.json({ ...phaseThreeReward, is_active: false })
    }),
  )
  const search = await screen.findByRole('searchbox', { name: 'Search rewards' })
  await user.type(search, 'coffee')
  await user.selectOptions(screen.getByLabelText('Reward type'), 'FREE_ITEM')
  await waitFor(() =>
    expect(
      params.some(
        (value) =>
          value.get('reward_type') === 'FREE_ITEM' &&
          value.get('search') === 'coffee' &&
          value.get('page_size') === '20',
      ),
    ).toBe(true),
  )
  await user.click(screen.getByRole('button', { name: 'Cards' }))
  expect(router.state.location.search).toContain('search=coffee')
  expect(router.state.location.search).toContain('type=FREE_ITEM')
  await user.click(screen.getByRole('button', { name: 'Deactivate reward' }))
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Save changes' }),
  )
  expect(await screen.findByRole('button', { name: 'Activate reward' })).toBeVisible()
  expect(writes).toEqual([{ is_active: false }])
})

test('reward analytics keeps catalog counts separate from filtered redemptions and ranks', async () => {
  const calls: URLSearchParams[] = []
  open(`/merchant/analytics?tab=rewards&branch=${east}&preset=TODAY`)
  server.use(
    http.get(`${base}/analytics/merchant/loyalty`, ({ request }) => {
      calls.push(new URL(request.url).searchParams)
      return HttpResponse.json({
        ...phaseTwoLoyaltyReport,
        reward_count: 3,
        active_reward_count: 2,
        rewards: fixturePage([{ reward_id: phaseThreeReward.id, name: 'Ranked coffee', count: 1 }]),
      })
    }),
    http.get(`${base}/analytics/merchant/branches`, ({ request }) => {
      calls.push(new URL(request.url).searchParams)
      return HttpResponse.json(phaseTwoBranchReport)
    }),
  )
  expect(await screen.findByText('Ranked coffee')).toBeVisible()
  const panel = screen.getByRole('heading', { name: 'Reward activity' }).closest('section')
  expect(panel).toHaveTextContent('Catalog rewards3')
  expect(panel).toHaveTextContent('Active catalog rewards2')
  expect(panel).toHaveTextContent('Redemptions1')
  expect(
    await screen.findByRole('heading', { name: 'Top five branches by redeemed points' }),
  ).toBeVisible()
  expect(calls).toHaveLength(2)
  expect(
    calls.every((params) => params.get('branch_id') === east && params.get('preset') === 'TODAY'),
  ).toBe(true)
  expect(calls.some((params) => params.get('include_reward_counts') === 'true')).toBe(true)
})

test('Google Wallet records distinguish save reports from class review and processed updates', async () => {
  const calls: URLSearchParams[] = []
  open(`/merchant/card?tab=google&branch=${east}&google_observation=REPORTED_SAVED`)
  server.use(
    http.get(`${base}/my/wallet/summary`, () =>
      HttpResponse.json({
        available: true,
        records: 1,
        device_reports: 1,
        pending: 0,
        completed: 1,
        failed: 0,
        google_save_links: 1,
        approved_classes: 0,
        classes: 1,
      }),
    ),
    http.get(`${base}/my/wallet/records`, ({ request }) => {
      calls.push(new URL(request.url).searchParams)
      return HttpResponse.json(
        fixturePage([
          {
            id: employeeId,
            customer_id: phaseTwoCustomer.id,
            customer_name: 'Reported cardholder',
            branch_id: east,
            branch_name: 'East branch',
            observation: 'REPORTED_SAVED',
            class_review: 'UNDER_REVIEW',
            created_at: phaseThreeDesign.updated_at,
            update_at: phaseThreeDesign.updated_at,
            update_status: 'COMPLETED',
          },
        ]),
      )
    }),
  )
  await waitFor(() => expect(screen.getByText('Reported cardholder')).toBeVisible())
  expect(screen.getByText('Under review')).toBeVisible()
  expect(screen.getByText('Processed', { exact: true })).toBeVisible()
  expect(screen.getByText(/do not confirm that a specific device received an update/)).toBeVisible()
  expect(screen.getByRole('link', { name: 'View details' })).toHaveAttribute(
    'href',
    `/merchant/customers/${phaseTwoCustomer.id}?branch=${east}`,
  )
  expect(calls[0]?.get('observation')).toBe('REPORTED_SAVED')
})

test('campaign review explains a blocked Google audience and confirms the eligible Apple channel', async () => {
  const id = '6dda1395-a72d-45f7-a04f-8fe124fb5d20'
  const stamp = '2026-12-27T09:00:00Z'
  const changes: unknown[] = []
  let draftRequests = 0
  const submissions: unknown[] = []
  const { user, router } = open('/merchant/marketing/new')
  server.use(
    http.get(`${base}/my/marketing/policy`, () =>
      HttpResponse.json({
        marketing_enabled: true,
        google_delivery_blocker: null,
        google_wallet_enabled: true,
        apple_marketing_supported: true,
        apple_delivery_blocker: null,
      }),
    ),
    http.post(`${base}/my/marketing/audience/preview`, async ({ request }) => {
      changes.push(await request.json())
      return HttpResponse.json({
        targeted_customers: 4,
        apple_registered_customers: 1,
        google_reported_saved_customers: 0,
        google_marketing_eligible_customers: 0,
        google_delivery_blocker: null,
        apple_marketing_eligible_customers: 1,
        apple_delivery_blocker: null,
      })
    }),
    http.post(`${base}/my/marketing/campaigns`, async ({ request }) => {
      draftRequests++
      changes.push(await request.json())
      return HttpResponse.json({ id }, { status: 201 })
    }),
    http.post(`${base}/my/marketing/campaigns/${id}/submit`, async ({ request }) => {
      submissions.push(await request.json())
      return HttpResponse.json({ id, status: 'SCHEDULED' }, { status: 202 })
    }),
    http.get(`${base}/my/marketing/campaigns/${id}`, () =>
      HttpResponse.json({
        id,
        title: 'Coffee offer',
        name: 'Weekly coffee',
        status: 'SCHEDULED',
        target_type: 'ALL_CUSTOMERS',
        selected_customer_ids: [],
        created_at: stamp,
        updated_at: stamp,
      }),
    ),
  )
  expect(await screen.findByRole('heading', { name: 'Create campaign' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: /^Next$/ }))
  expect(screen.getByLabelText(/Campaign name/)).toBeInvalid()
  for (const [label, value] of [
    ['Campaign name', 'Weekly coffee'],
    ['Title in Arabic', 'عرض القهوة'],
    ['Title in English', 'Coffee offer'],
    ['Message in Arabic', 'عرض خاص للقهوة'],
    ['Message in English', 'A loyalty coffee offer'],
  ] as const)
    fireEvent.change(screen.getByLabelText(label, { exact: false }), { target: { value } })
  await user.click(screen.getByRole('button', { name: /^Next$/ }))
  await user.selectOptions(await screen.findByLabelText('Audience segment'), 'visits')
  fireEvent.change(screen.getByLabelText('Minimum completed visits'), { target: { value: '3' } })
  await user.click(screen.getByRole('button', { name: /^Next$/ }))
  await screen.findByLabelText('Delivery timing')
  await user.click(screen.getByRole('button', { name: /^Next$/ }))
  await screen.findByText('Eligible for Google notifications')
  expect(screen.getByRole('button', { name: 'Confirm delivery' })).toBeDisabled()
  expect(await screen.findByText(/no saved or registered cards/i)).toBeVisible()
  await user.click(screen.getByRole('button', { name: /^Previous$/ }))
  await user.selectOptions(await screen.findByLabelText('Wallet provider'), 'BOTH')
  await user.click(screen.getByRole('button', { name: /^Next$/ }))
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Confirm delivery' })).toBeEnabled(),
  )
  await user.click(screen.getByRole('button', { name: 'Confirm delivery' }))
  expect(draftRequests).toBe(0)
  expect(changes[0]).toEqual({
    target_type: 'ALL_CUSTOMERS',
    selected_customer_ids: [],
    audience_filters: { branch_ids: [], minimum_visits: 3 },
  })
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', {
      name: /^Confirm$/,
    }),
  )
  await waitFor(() => expect(router.state.location.pathname).toBe(`/merchant/marketing/${id}`))
  expect(draftRequests).toBe(1)
  expect(changes).toContainEqual(expect.objectContaining({ delivery_provider: 'BOTH' }))
  expect(submissions).toEqual([{ idempotency_key: expect.any(String), scheduled_at: null }])
})

test('campaign cards preserve filters through history and cancel a scheduled campaign exactly once', async () => {
  const stamp = '2026-12-27T09:00:00Z'
  const entry = {
    ...phaseTwoCustomer,
    id: '8c493bfb-a553-4e15-bc58-d0225664b011',
    name: 'Scheduled offer',
    title: 'Coffee offer',
    status: 'SCHEDULED',
    target_type: 'ALL_CUSTOMERS',
    scheduled_at: stamp,
    started_at: null,
    completed_at: null,
    created_at: stamp,
    updated_at: stamp,
    targeted_customers: 12,
    selected_customer_ids: [],
  }
  let cancelled = 0
  const { user, router } = open('/merchant/marketing?tab=campaigns&view=cards&status=SCHEDULED')
  server.use(
    http.get(`${base}/my/marketing/birthday`, () => HttpResponse.json(null)),
    http.get(`${base}/my/marketing/campaigns`, ({ request }) => {
      const params = new URL(request.url).searchParams
      expect(params.get('status')).toBe('SCHEDULED')
      return HttpResponse.json(fixturePage([entry]))
    }),
    http.get(`${base}/my/marketing/campaigns/${entry.id}`, () =>
      HttpResponse.json({
        ...entry,
        status: cancelled ? 'CANCELLED' : entry.status,
      }),
    ),
    http.get(`${base}/my/marketing/campaigns/${entry.id}/events`, () =>
      HttpResponse.json(
        fixturePage([{ id: entry.id, action: 'marketing.campaign_scheduled', created_at: stamp }]),
      ),
    ),
    http.post(`${base}/my/marketing/campaigns/${entry.id}/cancel`, () => {
      cancelled++
      return HttpResponse.json({ ...entry, status: 'CANCELLED' })
    }),
  )
  expect(await screen.findByRole('heading', { name: entry.name })).toBeVisible()
  await user.click(screen.getByRole('link', { name: 'View details' }))
  expect(router.state.location.search).toContain('view=cards')
  expect(router.state.location.search).toContain('status=SCHEDULED')
  await user.click(await screen.findByRole('link', { name: 'History' }))
  expect(await screen.findByText('Campaign scheduled')).toBeVisible()
  await user.click(screen.getByRole('link', { name: 'Overview' }))
  await user.click(await screen.findByRole('button', { name: 'Cancel campaign' }))
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel campaign' }),
  )
  expect(await screen.findByText('Cancelled', { exact: true })).toBeVisible()
  expect(cancelled).toBe(1)
  await user.click(screen.getByRole('link', { name: 'Campaigns' }))
  expect(router.state.location.search).toContain('view=cards')
})

test('redeem-only staff use authorized search and cannot switch branches or open transactions', async () => {
  const clerk = { ...employee, permissions: ['rewards.redeem'] }
  const { user, router } = open('/employee/service', ownerEntitlement, clerk)
  let searchRequests = 0
  server.use(
    http.post(`${base}/my/rewards/customer-lookup`, async ({ request }) => {
      searchRequests++
      expect(await request.json()).toEqual({ search: 'Fixture', page: 1, page_size: 20 })
      return HttpResponse.json(fixturePage([phaseTwoCustomer]))
    }),
    http.post(`${base}/my/rewards/redemptions/preview`, async ({ request }) => {
      expect(await request.json()).toMatchObject({
        customer_id: phaseTwoCustomer.id,
        branch_id: east,
      })
      return HttpResponse.json({
        customer: phaseTwoCustomer,
        points_balance: 20,
        redeemable_balance: 14,
        rewards: fixturePage([{ ...phaseThreeReward, eligible: true }]),
      })
    }),
  )
  const search = await screen.findByLabelText('Search name or phone')
  expect(searchRequests).toBe(0)
  await user.type(search, 'Fixture')
  await user.click(await screen.findByRole('button', { name: phaseTwoCustomer.full_name }))
  expect(await screen.findByText(/Points available to redeem/)).toHaveTextContent('14')
  expect(screen.queryByRole('button', { name: 'Earn points' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Scan next customer' }))
  expect(await screen.findByLabelText('Search name or phone')).toHaveValue('')
  expect(searchRequests).toBe(1)
  await act(() => router.navigate(`/employee/service?branch=${west}`))
  expect(screen.queryByRole('button', { name: 'Start camera' })).toBeNull()
  await act(() => router.navigate('/employee/transactions'))
  expect(screen.getByRole('heading', { name: 'Access denied' })).toBeVisible()
})

test.each([true, false])(
  'customer recovery honors the employee grant independently of owner-only subscription queries (%s)',
  async (granted) => {
    const clerk = {
      ...employee,
      permissions: ['customers.view', ...(granted ? ['customers.recover'] : [])],
    }
    const { user } = open(
      `/employee/customers/${phaseTwoCustomer.id}?tab=card`,
      ownerEntitlement,
      clerk,
    )
    let recoveryRequests = 0
    let billingRequests = 0
    server.use(
      http.get(`${base}/my/subscription/branches`, () => {
        billingRequests++
        return HttpResponse.json(problem('INSUFFICIENT_PERMISSIONS'), { status: 403 })
      }),
      http.get(`${base}/my/customers/${phaseTwoCustomer.id}`, () =>
        HttpResponse.json(phaseTwoDetail),
      ),
      http.get(`${base}/my/customers/${phaseTwoCustomer.id}/wallet`, () =>
        HttpResponse.json(phaseTwoWallet),
      ),
      http.post(
        `${base}/my/customers/${phaseTwoCustomer.id}/recovery-links`,
        async ({ request }) => {
          recoveryRequests++
          expect(await request.json()).toEqual({ identity_verified: true })
          return HttpResponse.json(
            {
              recovery_url: 'https://example.test/recover#token=disposable',
              expires_at: '2026-12-29T12:00:00Z',
            },
            { status: 201 },
          )
        },
      ),
    )
    await screen.findByText('The customer’s loyalty account is active.')
    if (granted) {
      await user.click(screen.getByRole('button', { name: 'Recover card access' }))
      const dialog = within(await screen.findByRole('dialog'))
      const create = dialog.getByRole('button', { name: 'Create one-time link' })
      expect(create).toBeDisabled()
      await user.click(dialog.getByRole('checkbox'))
      await user.click(create)
      expect(await dialog.findByRole('textbox', { name: 'Private recovery link' })).toHaveAttribute(
        'readonly',
      )
    } else {
      expect(screen.queryByRole('button', { name: 'Recover card access' })).toBeNull()
    }
    expect(recoveryRequests).toBe(granted ? 1 : 0)
    expect(billingRequests).toBe(0)
  },
)

test('Loyalty Card proximity saves independent provider settings for the selected branch', async () => {
  const { user } = open(`/merchant/card?branch=${east}&tab=proximity`)
  const writes: unknown[] = []
  const branch = {
    id: east,
    name: 'East branch',
    latitude: 31.53,
    longitude: 35.12,
    proximity_enabled: true,
    proximity_radius: 1000,
    apple_proximity_enabled: true,
    google_proximity_enabled: true,
    proximity_message_ar: null,
    proximity_message_en: null,
  }
  server.use(
    http.get(`${base}/my/merchant/proximity`, () =>
      HttpResponse.json({ apple: { eligible_locations: 11 }, google: { eligible_locations: 21 } }),
    ),
    http.get(`${base}/my/branches/${east}`, () => HttpResponse.json(branch)),
    http.patch(`${base}/my/branches/${east}`, async ({ request }) => {
      writes.push(await request.json())
      return HttpResponse.json({
        ...branch,
        google_proximity_enabled: false,
        approach_locations: [{ latitude: 31.54, longitude: 35.12, label: 'Gate' }],
      })
    }),
  )
  const apple = await screen.findByRole('checkbox', { name: /nearby pass relevance/i })
  const google = screen.getByRole('checkbox', { name: /nearby locations in Google Wallet/i })
  expect(apple).toBeChecked()
  await user.click(google)
  expect(await screen.findByText(/Some locations may be omitted/)).toBeVisible()
  expect(screen.getByText(/Add a second distinct location/)).toBeVisible()
  const second = within(screen.getByRole('group', { name: /2 · Approach location/ }))
  const lat = second.getByLabelText(/Latitude/i)
  const lng = second.getByLabelText(/Longitude/i)
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(writes).toHaveLength(0)
  await user.type(lat, '31.53')
  await user.type(lng, '35.12')
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByText(/different from the other points/)).toBeVisible()
  expect(writes).toHaveLength(0)
  await user.clear(lat)
  await user.type(lat, '31.54')
  await user.type(screen.getByLabelText(/Location 2 label/), 'Gate')
  await user.click(screen.getByRole('link', { name: 'Google Wallet' }))
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel' }),
  )
  expect(lat).toHaveValue('31.54')
  await user.click(screen.getByRole('button', { name: 'Add location' }))
  expect(screen.getByRole('group', { name: /3 · Approach location/ })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Remove location 3' }))
  expect(screen.queryByRole('button', { name: 'Remove location 2' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByText('Branch proximity settings saved.')).toBeVisible()
  expect(writes).toEqual([
    {
      latitude: 31.53,
      longitude: 35.12,
      apple_proximity_enabled: true,
      location_label: null,
      proximity_radius: 1000,
      approach_locations: [{ latitude: 31.54, longitude: 35.12, label: 'Gate' }],
      google_proximity_enabled: false,
    },
  ])
})

test('notification history shows the Google skip reason and exposes reward alert settings', async () => {
  const { user } = open('/merchant/marketing?tab=notifications')
  const row = {
    campaign_id: '8c493bfb-a553-4e15-bc58-d0225664b011',
    customer_id: phaseTwoCustomer.id,
    branch_id: east,
    name: 'Loyalty offer',
    title: 'Offer',
    title_ar: null,
    title_en: null,
    provider: 'GOOGLE',
    status: 'SKIPPED',
    reason: 'GOOGLE_PASS_NOT_SAVED_OR_ACTIVE',
    attempt_count: 0,
    accepted_at: null,
    updated_at: '2026-12-27T09:00:00Z',
  }
  const states: Array<string | null> = []
  server.use(
    http.get(`${base}/my/marketing/policy`, () =>
      HttpResponse.json({
        marketing_enabled: false,
        google_delivery_blocker: 'GOOGLE_WALLET_DISABLED',
        apple_balance_notifications: true,
        google_balance_notifications: false,
      }),
    ),
    http.get(`${base}/analytics/merchant/marketing`, () =>
      HttpResponse.json({
        total_campaigns: 1,
        distinct_targeted_customers: 1,
        statuses: { COMPLETED: 1 },
        google: { accepted: 0, failed: 0, skipped: 1, pending: 0 },
        apple: { accepted: 0, failed: 0, skipped: 0, pending: 0 },
      }),
    ),
    http.get(`${base}/my/marketing/notifications`, ({ request }) => {
      const state = new URL(request.url).searchParams.get('status')
      states.push(state)
      return HttpResponse.json(
        fixturePage(
          state === 'FAILED'
            ? []
            : [
                row,
                {
                  ...row,
                  provider: 'APPLE',
                  status: 'ACCEPTED',
                  reason: null,
                  name: 'Apple update',
                },
                {
                  ...row,
                  campaign_id: east,
                  status: 'PENDING',
                  reason: 'GOOGLE_RATE_LIMIT',
                  name: 'Retry',
                },
                {
                  ...row,
                  campaign_id: west,
                  status: 'SKIPPED',
                  reason: 'GOOGLE_NOTIFICATION_QUOTA',
                  name: 'Limited',
                },
              ],
        ),
      )
    }),
  )
  await waitFor(() =>
    expect(screen.getByText('The Google card is not saved or is no longer active.')).toBeVisible(),
  )
  expect(screen.getByText(/Neither confirms/)).toBeVisible()
  expect(screen.getByText('Queued for retry')).toBeVisible()
  expect(screen.getByText(/Google is temporarily limiting/)).toBeVisible()
  expect(screen.getByText(/notification limit for this card/)).toBeVisible()
  expect(screen.getByRole('img', { name: 'Attempts tracked per pass update' })).toBeVisible()
  await user.click(screen.getByText('Notification settings'))
  expect(screen.getByText('Apple Wallet · Active')).toBeVisible()
  expect(screen.getByText('Google Wallet · Inactive')).toBeVisible()
  expect(
    screen.getByRole('checkbox', { name: 'Automatic reward eligibility alerts' }),
  ).toBeVisible()
  expect(await screen.findByText('Loyalty offer')).toBeVisible()
  await user.selectOptions(screen.getByLabelText('Status'), 'FAILED')
  await waitFor(() => expect(states).toEqual([null, 'FAILED']))
  await waitFor(() => expect(screen.queryByText('Loyalty offer')).toBeNull())
})

test('the recurring birthday campaign shows its latest outcomes and opens its shared settings', async () => {
  server.use(
    http.get(`${base}/my/marketing/campaigns`, () => HttpResponse.json(fixturePage([]))),
    http.get(`${base}/my/marketing/birthday`, () =>
      HttpResponse.json({
        enabled: true,
        delivery_provider: 'BOTH',
        local_time: '09:00:00',
        days_before: 0,
        title_ar: 'هدية عيد الميلاد',
        title_en: 'A birthday gift',
        message_ar: 'عيد ميلاد سعيد',
        message_en: 'Happy birthday',
        next_run_at: '2026-12-30T07:00:00Z',
        last_execution: {
          created_at: '2026-12-29T07:00:00Z',
          apple: { accepted: 2, pending: 1, skipped: 0, failed: 0 },
          google: { accepted: 1, pending: 0, skipped: 1, failed: 0 },
        },
      }),
    ),
    http.get(`${base}/my/marketing/policy`, () => HttpResponse.json({ marketing_enabled: true })),
  )
  const { user, router } = open(`/merchant/marketing?tab=campaigns&branch=${east}`)
  expect(await screen.findByText(/Provider accepted 3 · Queued or processing 1/)).toBeVisible()
  expect(screen.getByText(/Next check/)).toBeVisible()
  await user.click(screen.getByRole('link', { name: 'Manage automatic birthdays' }))
  const params = new URLSearchParams(router.state.location.search)
  expect(params.get('branch')).toBe(east)
  expect(params.get('tab')).toBe('birthday')
  expect(await screen.findByDisplayValue('A birthday gift')).toBeVisible()
})

test('program changes require confirmation and use the last server version', async () => {
  const { user } = open('/merchant/loyalty')
  let program = phaseTwoLoyalty
  const requests: unknown[] = []
  server.use(
    http.get(`${base}/my/loyalty/settings`, () => HttpResponse.json(program)),
    http.post(`${base}/my/loyalty/settings/program`, async ({ request }) => {
      requests.push(await request.json())
      if (requests.length === 1)
        return HttpResponse.json(problem('LOYALTY_BALANCES_OUTSTANDING'), { status: 409 })
      program = { ...program, program_type: 'STAMPS', version: program.version + 1 }
      return HttpResponse.json(program)
    }),
  )
  const change = async () => {
    await user.click(await screen.findByRole('button', { name: 'Switch to Stamps' }))
    const dialog = within(await screen.findByRole('alertdialog'))
    expect(dialog.getByText(/every customer and branch balance must be zero/i)).toBeVisible()
    await user.click(dialog.getByRole('button', { name: 'Confirm' }))
  }
  await change()
  expect(await screen.findByText(/a customer or branch still has a balance/i)).toBeVisible()
  expect(screen.getByText('Active program: Points')).toBeVisible()
  await change()
  expect(await screen.findByText('Active program: Stamps')).toBeVisible()
  expect(requests).toEqual(
    Array(2).fill({ program_type: 'STAMPS', expected_version: phaseTwoLoyalty.version }),
  )
})

test('eligible product writes retain the selected branch and preserve input after failure', async () => {
  const { user } = open(`/merchant/loyalty?branch=${east}&tab=earning`)
  const products: Schema['ProductResponse'][] = []
  const writes: Array<{ method: string; body: unknown }> = []
  const draft = { name_ar: 'قهوة', name_en: 'Coffee', branch_id: east, is_active: true }
  const product = { ...draft, id: west, name: draft.name_en }
  const endpoint = `${base}/my/loyalty/products`
  server.use(
    http.get(`${base}/my/loyalty/settings`, () =>
      HttpResponse.json({ ...phaseTwoLoyalty, program_type: 'STAMPS' }),
    ),
    http.get(endpoint, ({ request }) => {
      const params = new URL(request.url).searchParams
      expect(params.get('branch_id')).toBe(east)
      expect(params.get('page_size')).toBe('20')
      return HttpResponse.json(fixturePage(products))
    }),
    http.post(endpoint, async ({ request }) => {
      writes.push({ method: request.method, body: await request.json() })
      if (writes.length === 1) return new HttpResponse(null, { status: 503 })
      products.push(product)
      return HttpResponse.json(product, { status: 201 })
    }),
    http.put(`${endpoint}/${west}`, async ({ request }) => {
      writes.push({ method: request.method, body: await request.json() })
      const updated = { ...product, is_active: false }
      products[0] = updated
      return HttpResponse.json(updated)
    }),
  )
  const name = await screen.findByLabelText(/Product name in English/)
  const save = screen.getByRole('button', { name: 'Save product' })
  await user.type(name, draft.name_en)
  await user.type(screen.getByLabelText(/Product name in Arabic/), draft.name_ar)
  await user.click(screen.getByRole('checkbox', { name: 'Apply only to this branch' }))
  await user.click(save)
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(name).toHaveValue(draft.name_en)
  expect(screen.getByLabelText(/Product name in Arabic/)).toHaveValue(draft.name_ar)
  await user.click(save)
  expect(await screen.findByText('Edit eligible product')).toBeVisible()
  await user.click(screen.getByRole('checkbox', { name: 'Eligible for earning' }))
  await user.click(save)
  const eligible = screen.getByRole('checkbox', { name: 'Eligible for earning' })
  await waitFor(() => expect(eligible).toBeEnabled())
  expect(save).toBeDisabled()
  expect(writes).toEqual([
    { method: 'POST', body: draft },
    { method: 'POST', body: draft },
    { method: 'PUT', body: { ...draft, is_active: false } },
  ])
  expect(eligible).not.toBeChecked()
})

test.each([
  { amount: '65.00', quantity: 13, manual: false },
  { amount: '35.00', quantity: 0, manual: false },
  { amount: '50.00', quantity: 0, manual: true },
])(
  'the shared stamp workflow records the full purchase with $quantity eligible units',
  async ({ amount, quantity: earned, manual }) => {
    const customer = { id: employeeId, full_name: 'Stamp customer' }
    const phone = '+1 (202) 555-0143'
    const { user } = open(`/merchant?branch=${east}`)
    const item = {
      id: west,
      name: 'Coffee',
      name_en: 'Coffee',
      name_ar: 'قهوة',
      branch_id: east,
      is_active: true,
    }
    const attempts: unknown[] = []
    server.use(
      http.get(`${base}/my/merchant`, () => HttpResponse.json({ ...shop, program_type: 'STAMPS' })),
      http.get(`${base}/analytics/merchant/dashboard`, () =>
        HttpResponse.json({
          ...ownerDashboard,
          program_type: 'STAMPS',
          alerts: [ownerBranches[0]],
        }),
      ),
      http.get(`${base}/my/loyalty/settings`, () =>
        HttpResponse.json({
          ...phaseTwoLoyalty,
          program_type: 'STAMPS',
          earning_mode: manual ? 'MANUAL' : 'QUANTITY_BASED',
        }),
      ),
      http.post(`${base}/my/loyalty/customer-lookup`, async ({ request }) => {
        expect(await request.json()).toEqual({ phone: '+12025550143' })
        return HttpResponse.json(customer)
      }),
      http.get(`${base}/my/loyalty/products`, ({ request }) => {
        const params = new URL(request.url).searchParams
        expect(params.get('branch_id')).toBe(east)
        expect(params.get('for_earning')).toBe('true')
        return HttpResponse.json(fixturePage([item]))
      }),
      http.post(`${base}/my/loyalty/earn/preview`, async ({ request }) => {
        attempts.push(await request.json())
        return HttpResponse.json({
          customer,
          branch_id: east,
          program_type: 'STAMPS',
          balance_before: 0,
          calculated_points: earned,
          balance_after: earned,
          purchase_amount: amount,
          currency: 'ILS',
          settings_version: 3,
        })
      }),
    )
    await waitFor(() => expect(screen.getByRole('button', { name: 'Earn stamps' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Earn stamps' }))
    const modal = within(await screen.findByRole('dialog', { name: 'Earn stamps' }))
    await user.type(modal.getByLabelText(/Customer card code or phone number/), phone)
    await user.click(modal.getByRole('button', { name: 'Find customer' }))
    const amountField = await modal.findByLabelText(/Purchase amount/)
    expect(amountField).toBeRequired()
    if (manual) await user.type(modal.getByLabelText(/^stamps/i), '0')
    if (earned) {
      const product = await modal.findByRole('button', { name: 'Coffee' })
      expect(
        amountField.compareDocumentPosition(product) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy()
      await user.click(product)
      const quantity = modal.getByRole('textbox', { name: 'Quantity for Coffee' })
      await user.clear(quantity)
      await user.type(quantity, String(earned))
    }
    await user.type(amountField, amount)
    await user.click(modal.getByRole('button', { name: 'Preview' }))
    expect(await modal.findByText(`Stamps to earn: ${earned}`)).toBeVisible()
    expect(modal.getByText(`Balance after confirmation: ${earned} stamps`)).toBeVisible()
    expect(attempts).toEqual([
      {
        customer_id: customer.id,
        branch_id: east,
        purchase_amount: amount,
        ...(manual
          ? { manual_points: 0 }
          : { products: earned ? [{ product_id: item.id, quantity: earned }] : [] }),
      },
    ])
  },
)

test('birthday settings validate the local schedule and save both language messages', async () => {
  const { user } = open('/merchant/marketing?tab=birthday')
  const requests: unknown[] = []
  server.use(
    http.get(`${base}/my/marketing/birthday`, () => HttpResponse.json(null)),
    http.get(`${base}/my/marketing/policy`, () =>
      HttpResponse.json({
        marketing_enabled: true,
        google_delivery_blocker: 'GOOGLE_PROMOTIONS_DISABLED',
      }),
    ),
    http.put(`${base}/my/marketing/birthday`, async ({ request }) => {
      const data = await request.json()
      requests.push(data)
      return HttpResponse.json(data)
    }),
  )
  await user.click(
    await screen.findByRole('checkbox', { name: 'Enable automatic birthday notifications' }),
  )
  expect(
    await screen.findByText(/delivery for the selected wallet provider is unavailable/i),
  ).toBeVisible()
  const days = screen.getByRole('textbox', { name: /Days before birthday/ })
  await user.clear(days)
  await user.type(days, '367')
  await user.type(
    screen.getByRole('textbox', { name: 'Birthday message in Arabic' }),
    'عيد ميلاد سعيد',
  )
  await user.type(
    screen.getByRole('textbox', { name: 'Birthday message in English' }),
    'Happy birthday!',
  )
  await user.click(screen.getByRole('button', { name: 'Save birthday settings' }))
  expect(await screen.findByText('Enter a whole number from 0 to 366.')).toBeVisible()
  expect(requests).toHaveLength(0)
  await user.clear(days)
  await user.type(days, '2')
  await user.click(screen.getByRole('button', { name: 'Save birthday settings' }))
  expect(await screen.findByText('Birthday notification settings saved.')).toBeVisible()
  expect(requests).toEqual([
    {
      enabled: true,
      delivery_provider: 'GOOGLE',
      days_before: 2,
      local_time: '09:00',
      message_ar: 'عيد ميلاد سعيد',
      message_en: 'Happy birthday!',
    },
  ])
})

test('reward alert changes keep the draft after a failed save and refresh only policy on success', async () => {
  const { user } = open('/merchant/marketing?tab=notifications')
  let writes = 0
  let reads = 0
  let reports = 0
  server.use(
    http.get(`${base}/my/marketing/policy`, () => {
      reads++
      return HttpResponse.json({
        marketing_enabled: true,
        reward_alerts_enabled: writes === 2,
        apple_balance_notifications: false,
        google_balance_notifications: true,
      })
    }),
    http.get(`${base}/analytics/merchant/marketing`, () => {
      reports++
      return HttpResponse.json({
        total_campaigns: 0,
        distinct_targeted_customers: 0,
        statuses: {},
        google: { accepted: 0, failed: 0, skipped: 0, pending: 0 },
        apple: { accepted: 0, failed: 0, skipped: 0, pending: 0 },
      })
    }),
    http.get(`${base}/my/marketing/notifications`, () => HttpResponse.json(fixturePage([]))),
    http.put(`${base}/my/marketing/reward-alerts`, async ({ request }) => {
      expect(await request.json()).toEqual({ enabled: true })
      writes++
      if (writes === 1) return HttpResponse.json(problem('SERVICE_UNAVAILABLE'), { status: 503 })
      return HttpResponse.json({ reward_alerts_enabled: true })
    }),
  )
  await user.click(await screen.findByText('Notification settings'))
  const toggle = await screen.findByRole('checkbox', {
    name: 'Automatic reward eligibility alerts',
  })
  expect(screen.getByText('Google Wallet · Active')).toBeVisible()
  await user.click(toggle)
  const save = screen.getByRole('button', { name: 'Save changes' })
  await user.click(save)
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(toggle).toBeChecked()
  expect(reads).toBe(1)
  await user.click(save)
  await waitFor(() => expect(reads).toBe(2))
  await waitFor(() => expect(toggle).toBeEnabled())
  expect(save).toBeDisabled()
  expect(toggle).toBeChecked()
  expect(writes).toBe(2)
  expect(reports).toBe(1)
})

test('marketing overview shows blocked providers and opens only recent server results', async () => {
  open('/merchant/marketing')
  server.use(
    http.get(`${base}/my/marketing/policy`, () =>
      HttpResponse.json({
        marketing_enabled: true,
        apple_delivery_blocker: 'APPLE_PROMOTIONS_DISABLED',
        google_delivery_blocker: 'GOOGLE_PROMOTIONS_DISABLED',
      }),
    ),
    http.get(`${base}/analytics/merchant/marketing`, () =>
      HttpResponse.json({
        total_campaigns: 1,
        distinct_targeted_customers: 1,
        statuses: { SENDING: 1 },
        google: { accepted: 0, failed: 0, skipped: 0, pending: 1 },
        apple: { accepted: 0, failed: 0, skipped: 1, pending: 0 },
      }),
    ),
    http.get(`${base}/my/marketing/campaigns`, ({ request }) => {
      const params = new URL(request.url).searchParams
      expect(params.get('page_size')).toBe('5')
      expect(params.get('sort_direction')).toBe('desc')
      return HttpResponse.json(fixturePage([{ id: east, title: 'Member news', status: 'SENDING' }]))
    }),
  )
  expect(await screen.findByText(/delivery are unavailable/i)).toBeVisible()
  expect(await screen.findByRole('link', { name: 'Member news' })).toHaveAttribute(
    'href',
    `/merchant/marketing/${east}`,
  )
})

test('old loyalty bookmarks open General Settings and show only configuration tabs', async () => {
  server.use(http.get(`${base}/my/loyalty/settings`, () => HttpResponse.json(phaseTwoLoyalty)))
  const { router } = open('/merchant/loyalty?tab=redemption')
  const navigation = within(await screen.findByRole('navigation', { name: 'Loyalty Program' }))
  expect(navigation.getAllByRole('link').map((link) => link.textContent)).toEqual([
    'General Settings',
    'Earning Rules',
    'Cross-Branch Redemption',
  ])
  expect(navigation.getByRole('link', { name: 'General Settings' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await act(() => router.navigate('/merchant/loyalty?tab=branch'))
  expect(navigation.getByRole('link', { name: 'General Settings' })).toHaveAttribute(
    'aria-current',
    'page',
  )
})

test('a cashier can quote and confirm a partial voucher or select the server maximum', async () => {
  const customer = { id: employeeId, full_name: 'Voucher customer' }
  const reward = {
    id: west,
    name: 'Coffee voucher',
    points_required: 100,
    reward_value: '4',
    currency: 'ILS',
    maximum_voucher_amount: '6',
    eligible: true,
    reward_type: 'VOUCHER',
  }
  const confirmations: unknown[] = []
  const { user } = open(`/merchant?branch=${east}`)
  server.use(
    http.post(`${base}/my/loyalty/customer-lookup`, () => HttpResponse.json(customer)),
    http.post(`${base}/my/rewards/redemptions/preview`, async ({ request }) => {
      const body = (await request.json()) as { voucher_amount?: string }
      if (body.voucher_amount) expect(body.voucher_amount).toBe('2')
      return HttpResponse.json({
        customer,
        redeemable_balance: 163,
        rewards: fixturePage([reward]),
        selected_reward: body.voucher_amount ? reward : null,
        voucher_amount: body.voucher_amount,
        expected_remaining_balance: 113,
        points_to_deduct: 50,
        remaining_voucher_amount: '4',
        settings_version: 2,
        reward_revision: '2026-12-24T12:00:00Z',
        balance_revision: 'a'.repeat(64),
      })
    }),
    http.post(`${base}/my/rewards/redemptions`, async ({ request }) => {
      confirmations.push(await request.json())
      return HttpResponse.json({ balance_after: 113 }, { status: 201 })
    }),
  )
  await user.click(await screen.findByRole('button', { name: 'Redeem points' }))
  const modal = within(await screen.findByRole('dialog', { name: 'Redeem points' }))
  await user.type(modal.getByLabelText(/Customer card code/), 'b'.repeat(32))
  await user.click(modal.getByRole('button', { name: 'Find customer' }))
  const amount = await modal.findByRole('textbox', { name: /Voucher amount/ })
  await user.type(amount, '1.5')
  await user.click(modal.getByRole('button', { name: 'Preview' }))
  expect(await modal.findByText(/Enter a whole amount/)).toBeVisible()
  await user.click(modal.getByRole('button', { name: 'Max' }))
  expect(amount).toHaveValue('6')
  await user.clear(amount)
  await user.type(amount, '2')
  await user.click(modal.getByRole('button', { name: 'Preview' }))
  expect(await modal.findByText('Points deducted: 50')).toBeVisible()
  expect(modal.getByText('Balance after confirmation: 113 points')).toBeVisible()
  await user.click(modal.getByRole('button', { name: 'Confirm' }))
  await waitFor(() =>
    expect(confirmations).toEqual([
      expect.objectContaining({ voucher_amount: '2', reward_id: west }),
    ]),
  )
})

test('reward activation names the current reward and waits for explicit replacement confirmation', async () => {
  const { user } = open(`/merchant/rewards?branch=${east}`)
  const prior = { ...phaseThreeReward, id: west, name_en: 'Current voucher' }
  const candidate = { ...phaseThreeReward, is_active: false }
  const requests: unknown[] = []
  server.use(
    http.get(`${base}/my/rewards`, () =>
      HttpResponse.json(fixturePage([{ ...candidate, is_active: requests.length > 1 }])),
    ),
    http.get(`${base}/my/rewards/active`, () => HttpResponse.json(prior)),
    http.get(`${base}/analytics/merchant/loyalty`, () => HttpResponse.json(phaseTwoLoyaltyReport)),
    http.patch(`${base}/my/rewards/${candidate.id}`, async ({ request }) => {
      requests.push(await request.json())
      return requests.length === 1
        ? HttpResponse.json(problem('ACTIVE_REWARD_CONFLICT'), { status: 409 })
        : HttpResponse.json({ ...candidate, is_active: true })
    }),
  )
  await user.click(await screen.findByRole('button', { name: 'Cards' }))
  const activate = await screen.findByRole('button', { name: 'Activate reward' })
  expect(activate).toBeEnabled()
  await user.click(activate)
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Save changes' }),
  )
  const replacement = within(
    await screen.findByRole('alertdialog', { name: 'Replace active reward' }),
  )
  expect(replacement.getByText(/deactivate Current voucher/)).toBeVisible()
  expect(requests).toEqual([{ is_active: true }])
  await user.click(replacement.getByRole('button', { name: 'Save changes' }))
  expect(await screen.findByRole('button', { name: 'Deactivate reward' })).toBeVisible()
  expect(requests[1]).toEqual({ is_active: true, replace_active_reward_id: west })
})

test('reactivation defaults to disabled and validates a custom inactivity threshold', async () => {
  const { user } = open('/merchant/marketing?tab=reactivation')
  const requests: unknown[] = []
  server.use(
    http.get(`${base}/my/marketing/reactivation`, () => HttpResponse.json(null)),
    http.get(`${base}/my/marketing/policy`, () => HttpResponse.json({ marketing_enabled: true })),
    http.put(`${base}/my/marketing/reactivation`, async ({ request }) => {
      const body = await request.json()
      requests.push(body)
      return HttpResponse.json({
        ...(body as Record<string, unknown>),
        next_run_at: '2026-12-31T07:00:00Z',
      })
    }),
  )
  const enabled = await screen.findByRole('checkbox', {
    name: 'Enable automatic customer reactivation',
  })
  const days = screen.getByRole('textbox', { name: 'Days without a visit' })
  expect(enabled).not.toBeChecked()
  expect(days).toHaveValue('20')
  expect(screen.getByText('No reactivation campaign has run yet.')).toBeVisible()
  await user.click(enabled)
  await user.clear(days)
  await user.type(days, '0')
  const save = screen.getByRole('button', { name: 'Save reactivation settings' })
  await user.click(save)
  expect(await screen.findByText('Enter an inactivity period from 1 to 366 days.')).toBeVisible()
  expect(requests).toEqual([])
  await user.clear(days)
  await user.type(days, '25')
  await user.click(save)
  expect(await screen.findByText('Customer reactivation settings saved.')).toBeVisible()
  expect(requests).toEqual([
    expect.objectContaining({
      inactivity_days: 25,
      local_time: '09:00',
      enabled: true,
      delivery_provider: 'BOTH',
      message_ar: expect.any(String),
      message_en: expect.any(String),
    }),
  ])
  expect(save).toBeDisabled()
})

test('proximity saves only after success and lets staff check the Apple job', async () => {
  const path = `/my/customers/${phaseTwoCustomer.id}`
  let enabled = true
  let requests = 0
  let finish = () => {}
  server.use(
    http.get(`${base}${path}`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('include_proximity')).toBe('true')
      return HttpResponse.json({
        ...phaseTwoDetail,
        proximity: { enabled, apple_update: enabled ? 'idle' : 'processed' },
      })
    }),
    http.put(`${base}${path}/proximity`, async ({ request }) => {
      requests++
      expect(await request.json()).toEqual({ enabled: false })
      if (requests === 1) {
        return HttpResponse.json(problem('SERVICE_UNAVAILABLE'), { status: 503 })
      }
      await new Promise<void>((resolve) => {
        finish = resolve
      })
      enabled = false
      return HttpResponse.json({ enabled, apple_update: 'queued' })
    }),
  )
  const { user } = open(`/merchant/customers/${phaseTwoCustomer.id}`)
  const control = await screen.findByRole('switch', { name: 'Proximity Notifications' })
  expect(control).toBeChecked()
  await user.click(control)
  const section = within(screen.getByRole('region', { name: 'Proximity Notifications' }))
  await section.findByRole('alert')
  expect(control).toBeChecked()
  await user.click(control)
  fireEvent.click(control)
  await waitFor(() => expect(requests).toBe(2))
  expect(control).toBeChecked()
  expect(control).toBeDisabled()
  await act(async () => finish())
  await waitFor(() => expect(control).not.toBeChecked())
  expect(section.getByRole('status')).toHaveTextContent('An Apple Wallet card update is queued.')
  await user.click(section.getByRole('button', { name: 'Check Apple update status' }))
  expect(await section.findByText(/Device application is unconfirmed/)).toBeVisible()
  expect(section.getByText(/Shared Google Wallet locations can still trigger/)).toBeVisible()
})

test.each([true, false])(
  'employee proximity uses the customer update permission (%s)',
  async (granted) => {
    const clerk = {
      ...employee,
      permissions: ['customers.view', ...(granted ? ['customers.update'] : [])],
    }
    const path = `/my/customers/${phaseTwoCustomer.id}`
    let changes = 0
    server.use(
      http.get(`${base}${path}`, () =>
        HttpResponse.json({
          ...phaseTwoDetail,
          proximity: { enabled: false, apple_update: 'not_registered' },
        }),
      ),
      http.put(`${base}${path}/proximity`, async ({ request }) => {
        changes++
        expect(await request.json()).toEqual({ enabled: true })
        return HttpResponse.json({ enabled: true, apple_update: 'not_registered' })
      }),
    )
    const { user } = open(`/employee/customers/${phaseTwoCustomer.id}`, ownerEntitlement, clerk)
    const control = await screen.findByRole('switch', { name: 'Proximity Notifications' })
    if (granted) {
      await user.click(control)
      await waitFor(() => expect(control).toBeChecked())
    } else {
      expect(control).toBeDisabled()
      await user.click(control)
      expect(control).not.toBeChecked()
      expect(screen.getByText(/requires permission to update customers/)).toBeVisible()
    }
    expect(changes).toBe(granted ? 1 : 0)
  },
)
