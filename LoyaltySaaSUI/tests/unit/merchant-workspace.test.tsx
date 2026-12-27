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

function open(path = '/merchant', entitlement = ownerEntitlement) {
  const owner = fixtureIdentity('MERCHANT_OWNER')
  writePreferences({ ...defaults, language: 'en' }, owner.id)
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(owner)),
    http.get(`${base}/my/merchant`, () => HttpResponse.json(shop)),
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
  const count = calls.length
  await act(() => router.navigate('/merchant?branch=invalid'))
  expect(await within(screen.getByRole('main')).findByText('Branch unavailable')).toBeVisible()
  expect(screen.queryByText('Returning customer')).toBeNull()
  expect(calls).toHaveLength(count)
})

test('merchant profile updates only owner fields and reflects the branding change across the workspace', async () => {
  const changes: unknown[] = []
  const { user } = open('/merchant/settings')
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
  expect(await screen.findByText('Fixture Employee')).toBeVisible()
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
