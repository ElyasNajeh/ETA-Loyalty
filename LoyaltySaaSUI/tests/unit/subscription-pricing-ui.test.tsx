import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { createMemoryRouter } from 'react-router'
import { beforeAll, expect, test } from 'vitest'
import { routes } from '@/app/router'
import { SessionApp } from '@/app/session-app'
import { AuthProvider } from '@/features/auth/provider'
import { defaults, writePreferences } from '@/features/preferences/preferences'
import { fixtureIdentity, problem } from '../fixtures/auth'
import { dashboardBranch, dashboardMerchant, dashboardPayment } from '../fixtures/dashboard'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1'
const settings = {
  annual_base_price: '400.00',
  annual_extra_branch_price: '200.00',
  semiannual_base_price: '250.00',
  semiannual_extra_branch_price: '150.00',
  default_trial_days: 14,
  auto_pricing_max_branches: 5,
  currency: 'USD',
  updated_at: '2026-12-22T04:00:00Z',
}

beforeAll(async () => {
  await Promise.all([
    import('@/features/workspace/workspace-shell'),
    import('@/features/subscriptions/layout'),
    import('@/features/subscriptions/pricing-page'),
    import('@/features/subscriptions/payments-page'),
    import('@/features/subscriptions/branch-page'),
  ])
}, 30_000)

test('individual checkout discards stale quotes and preserves the confirmed payment across an uncertain result', async () => {
  const identity = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  const root = `${base}/merchants/${dashboardMerchant}`
  const branch = { id: dashboardBranch, name: 'North Branch', is_active: true }
  const requests: unknown[] = []
  const submissions: unknown[] = []
  let quoteNumber = 0
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.get(root, () =>
      HttpResponse.json({ id: dashboardMerchant, name: 'Cedar Market', is_active: true }),
    ),
    http.get(`${root}/subscription/branches/${dashboardBranch}`, () =>
      HttpResponse.json({
        merchant_id: dashboardMerchant,
        status: 'INACTIVE',
        branch,
        period: null,
        merchant_active: true,
        purchase_type: 'NEW_SUBSCRIPTION',
        trial_allowed: true,
        business_date: '2026-12-22',
      }),
    ),
    http.get(`${base}/subscriptions/periods`, () =>
      HttpResponse.json({ items: [], page: 1, page_size: 20, total: 0, total_pages: 0 }),
    ),
    http.post(`${root}/subscription/purchase/preview`, async ({ request }) => {
      requests.push(await request.json())
      return HttpResponse.json({
        subscription_type: 'SEMI_ANNUAL',
        payment_type: 'NEW_SUBSCRIPTION',
        starts_at: '2026-12-22T04:00:00Z',
        expires_at: '2027-06-22T04:00:00Z',
        original_price: '250.00',
        final_price: '230.50',
        discount: '19.50',
        quote: String(++quoteNumber).repeat(64),
        quoted_at: settings.updated_at,
      })
    }),
    http.post(`${root}/subscription/purchase`, async ({ request }) => {
      submissions.push(await request.json())
      if (submissions.length === 1)
        return HttpResponse.json(problem('STALE_PRICE_QUOTE'), { status: 409 })
      if (submissions.length === 2)
        return HttpResponse.json(problem('SERVICE_UNAVAILABLE'), { status: 503 })
      return HttpResponse.json(
        { payment: { id: dashboardPayment }, subscription: { id: dashboardPayment } },
        { status: 201 },
      )
    }),
  )
  const user = userEvent.setup()
  const path = `/admin/merchants/${dashboardMerchant}/subscription/branches/${dashboardBranch}`
  render(
    <AuthProvider>
      <SessionApp router={createMemoryRouter(routes, { initialEntries: [path] })} />
    </AuthProvider>,
  )
  await user.click(await screen.findByRole('button', { name: 'Activate subscription' }))
  await user.selectOptions(screen.getByRole('combobox', { name: /^Plan/ }), 'SEMI_ANNUAL')
  await user.click(screen.getByRole('checkbox', { name: 'Custom pricing' }))
  const quote = screen.getByRole('button', { name: /^Preview$/ })
  const amount = screen.getByRole('textbox', { name: /Agreed price/ })
  await user.click(quote)
  expect(amount).toHaveFocus()
  expect(requests).toEqual([])
  await user.type(amount, '230.50')
  await user.click(quote)
  expect(await screen.findByText('$230.50')).toBeVisible()

  const review = screen.getByRole('button', { name: 'Review payment' })
  const paidAt = screen.getByLabelText(/Actual payment date/)
  fireEvent.change(paidAt, { target: { value: '2026-12-23' } })
  await user.click(review)
  expect(await screen.findByText('Enter a valid payment date on or before today.')).toBeVisible()
  expect(submissions).toEqual([])
  fireEvent.change(paidAt, { target: { value: '2026-12-20' } })

  async function confirm() {
    await user.click(review)
    await user.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', {
        name: 'Record payment',
      }),
    )
  }
  await confirm()
  await waitFor(() => expect(review).toBeDisabled())
  expect(screen.queryByText('$230.50')).not.toBeInTheDocument()
  expect(amount).toHaveValue('230.50')
  await user.click(quote)
  await screen.findByText('$230.50')
  await confirm()
  await user.click(await screen.findByRole('button', { name: 'Retry same confirmation' }))
  expect(await screen.findByRole('button', { name: 'Download receipt' })).toBeVisible()
  expect(requests).toHaveLength(2)
  expect(requests[1]).toEqual(requests[0])
  expect(submissions).toHaveLength(3)
  expect(submissions[2]).toEqual(submissions[1])
  expect(submissions[1]).toMatchObject({
    branch_ids: [dashboardBranch],
    payment: { amount: '230.50', paid_at: '2026-12-20', quote: '2'.repeat(64) },
  })
}, 20_000)

test('pricing retains a stale draft until the administrator explicitly reloads updated settings', async () => {
  const identity = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  let changed = false
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.get(`${base}/subscriptions/settings`, () =>
      HttpResponse.json(
        changed
          ? { ...settings, annual_base_price: '475.00', updated_at: '2026-12-22T05:00:00Z' }
          : settings,
      ),
    ),
    http.patch(`${base}/subscriptions/settings`, async ({ request }) => {
      expect(await request.json()).toMatchObject({
        expected_updated_at: settings.updated_at,
        annual_base_price: '390.25',
      })
      changed = true
      return HttpResponse.json(problem('STALE_SUBSCRIPTION_SETTINGS'), { status: 409 })
    }),
  )
  const user = userEvent.setup()
  render(
    <AuthProvider>
      <SessionApp
        router={createMemoryRouter(routes, { initialEntries: ['/admin/subscriptions/pricing'] })}
      />
    </AuthProvider>,
  )
  const annual = await screen.findByRole(
    'textbox',
    { name: 'Annual first branch (USD)' },
    { timeout: 12_000 },
  )
  await user.clear(annual)
  await user.type(annual, '390.25')
  expect(screen.getByText('$590.25')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Save changes' }),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('Pricing settings changed')
  expect(annual).toHaveValue('390.25')
  await user.click(screen.getByRole('button', { name: 'Discard edits and reload' }))
  expect(await screen.findByText('$675.00')).toBeVisible()
  expect(annual).toHaveValue('475.00')
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
}, 25_000)

test('payment filters reset pagination and replace the totals for the complete filter scope', async () => {
  const identity = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  const page = { items: [], total: 0, page: 1, page_size: 20, total_pages: 0 }
  const requests: URLSearchParams[] = []
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.get(`${base}/subscriptions/payments`, ({ request }) => {
      requests.push(new URL(request.url).searchParams)
      return HttpResponse.json(page)
    }),
    http.get(`${base}/subscriptions/payments/summary`, async ({ request }) => {
      const params = new URL(request.url).searchParams
      expect(params.has('page')).toBe(false)
      expect(params.has('page_size')).toBe(false)
      if (params.get('payment_method') === 'CASH') {
        await delay(250)
        return HttpResponse.json({ total: '75.00', count: 1, cash: '75.00', bank_transfer: '0.00' })
      }
      return HttpResponse.json({
        total: '1010.00',
        count: 22,
        cash: '75.00',
        bank_transfer: '935.00',
      })
    }),
  )
  const router = createMemoryRouter(routes, { initialEntries: ['/admin/payments?page=2'] })
  render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  expect(await screen.findByText('$1,010.00')).toBeVisible()
  expect(requests[0]?.get('page')).toBe('2')
  await userEvent.selectOptions(screen.getByLabelText('Payment method'), 'CASH')
  expect(screen.queryByText('$1,010.00')).toBeNull()
  expect(await screen.findByText('$0.00')).toBeVisible()
  expect(screen.getAllByText('$75.00')).toHaveLength(2)
  expect(router.state.location.search).toBe('?payment_method=CASH')
  await waitFor(() => {
    expect(requests.at(-1)?.get('page')).toBe('1')
    expect(requests.at(-1)?.get('payment_method')).toBe('CASH')
  })
})

test('an uncertain batch payment reuses the original idempotency key and branch allocations', async () => {
  const identity = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  const merchant = '180be3eb-c73e-4554-9026-552f19dd6390'
  const branches = [
    { id: '09757338-f190-4057-9168-fbcd1ed571dc', name: 'Main Office', is_active: true },
    { id: '61a0a303-33dc-4a7a-bdeb-7875e7880f4e', name: 'North Branch', is_active: true },
  ]
  const root = `${base}/merchants/${merchant}`
  const submitted: unknown[] = []
  const recorded = '75ca163b-350b-4a28-84f5-3eb9587e9eac'
  const empty = { items: [], total: 0, page: 1, page_size: 20, total_pages: 0 }
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.get(root, () =>
      HttpResponse.json({ id: merchant, name: 'Cedar Market', is_active: true, logo: null }),
    ),
    http.get(`${base}/subscriptions/branches`, () => HttpResponse.json(empty)),
    http.get(`${base}/subscriptions/branches/summary`, () =>
      HttpResponse.json({ active: 0, expired: 0, trial: 0, inactive: 2, upcoming: {} }),
    ),
    http.get(`${root}/subscription/workspace`, () =>
      HttpResponse.json({ business_date: '2026-12-22' }),
    ),
    http.get(`${root}/subscription/branches`, () =>
      HttpResponse.json({ ...empty, items: branches, total: 2, total_pages: 1 }),
    ),
    http.post(`${root}/subscription/purchase/batch/preview`, () =>
      HttpResponse.json({
        total: '600.00',
        branches: branches.map((branch, index) => ({
          branch,
          status: index === 0 ? 'ACTIVE' : 'INACTIVE',
          current_expiration: index === 0 ? '2027-12-22T04:00:00Z' : null,
          quote: {
            subscription_type: 'ANNUAL',
            payment_type: index === 0 ? 'RENEWAL' : 'NEW_SUBSCRIPTION',
            starts_at: index === 0 ? '2027-12-22T04:00:00Z' : settings.updated_at,
            expires_at: index === 0 ? '2028-12-22T04:00:00Z' : '2027-12-22T04:00:00Z',
            original_price: index === 0 ? '400.00' : '200.00',
            final_price: index === 0 ? '400.00' : '200.00',
            discount: '0.00',
            quote: (index === 0 ? 'a' : 'b').repeat(64),
            quoted_at: settings.updated_at,
          },
        })),
      }),
    ),
    http.post(`${root}/subscription/purchase/batch`, async ({ request }) => {
      submitted.push(await request.json())
      return submitted.length === 1
        ? HttpResponse.json(problem('SERVICE_UNAVAILABLE'), { status: 503 })
        : HttpResponse.json({ id: recorded, total: '600.00' }, { status: 201 })
    }),
  )
  const user = userEvent.setup()
  const path = `/admin/merchants/${merchant}/subscription`
  render(
    <AuthProvider>
      <SessionApp router={createMemoryRouter(routes, { initialEntries: [path] })} />
    </AuthProvider>,
  )
  await user.click(await screen.findByRole('button', { name: 'Process multiple branches' }))
  for (const { name } of branches) {
    await user.click(await screen.findByRole('checkbox', { name: new RegExp(name) }))
  }
  await user.click(screen.getByRole('button', { name: 'Preview' }))
  expect(await screen.findByText('$600.00')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Review payment' }))
  const dialog = await screen.findByRole('alertdialog')
  expect(submitted).toEqual([])
  await user.click(within(dialog).getByRole('button', { name: 'Record payment' }))
  await user.click(await screen.findByRole('button', { name: 'Retry same confirmation' }))
  expect(await screen.findByRole('link', { name: 'Related payments' })).toHaveAttribute(
    'href',
    `${path}/payments?batch_id=${recorded}`,
  )
  expect(submitted).toHaveLength(2)
  expect(submitted[1]).toEqual(submitted[0])
  expect(submitted[0]).toMatchObject({
    total: '600.00',
    idempotency_key: expect.any(String),
    branches: [
      { branch_id: branches[0]?.id, amount: '400.00', quote: 'a'.repeat(64) },
      { branch_id: branches[1]?.id, amount: '200.00', quote: 'b'.repeat(64) },
    ],
  })
}, 20_000)

test('an independent branch trial extension requires a new quote when another admin changes it', async () => {
  const identity = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  const root = `${base}/merchants/${dashboardMerchant}`
  const path = `${root}/subscription/trial/extension`
  const starts = '2026-12-20T10:00:00Z'
  const initialEnd = '2026-12-26T10:00:00Z'
  const updatedEnd = '2026-12-28T10:00:00Z'
  const appliedEnd = '2026-12-30T10:00:00Z'
  let ends = initialEnd
  const confirmed: unknown[] = []
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.get(root, () =>
      HttpResponse.json({
        id: dashboardMerchant,
        name: 'Cedar Market',
        is_active: true,
        logo: null,
      }),
    ),
    http.get(`${root}/subscription/branches/${dashboardBranch}`, () =>
      HttpResponse.json({
        merchant_id: dashboardMerchant,
        status: 'TRIAL',
        branch: { id: dashboardBranch, name: 'Main Office', is_active: true },
        period: {
          id: dashboardPayment,
          branch_count: 1,
          subscription_type: 'TRIAL',
          starts_at: starts,
          expires_at: ends,
          final_price: '0.00',
        },
        merchant_active: true,
        prepaid_starts_at: null,
        coverage_ends_at: ends,
        remaining_days: 3,
        purchase_type: 'NEW_SUBSCRIPTION',
        trial_allowed: false,
        extension_allowed: true,
        business_date: '2026-12-22',
      }),
    ),
    http.post(`${path}/preview`, async ({ request }) => {
      expect(await request.json()).toEqual({ days: 2, branch_id: dashboardBranch })
      return HttpResponse.json({
        starts_at: starts,
        expires_at: ends === initialEnd ? updatedEnd : appliedEnd,
        current_expiration: ends,
        branch_count: 1,
        cost: '0.00',
      })
    }),
    http.post(path, async ({ request }) => {
      confirmed.push(await request.json())
      if (confirmed.length === 1) {
        ends = updatedEnd
        return HttpResponse.json(problem('STALE_TRIAL_PREVIEW'), { status: 409 })
      }
      ends = appliedEnd
      return HttpResponse.json({ id: dashboardPayment, expires_at: appliedEnd })
    }),
  )
  const user = userEvent.setup()
  render(
    <AuthProvider>
      <SessionApp
        router={createMemoryRouter(routes, {
          initialEntries: [
            `/admin/merchants/${dashboardMerchant}/subscription/branches/${dashboardBranch}`,
          ],
        })}
      />
    </AuthProvider>,
  )
  await user.click(await screen.findByRole('button', { name: 'Extend trial' }))
  const duration = await screen.findByRole('textbox', { name: /Additional days/ })
  await user.clear(duration)
  await user.type(duration, '2')
  const preview = screen.getByRole('button', { name: 'Preview' })
  const extend = screen.getByRole('button', { name: 'Extend trial' })
  expect(extend).toBeDisabled()
  await user.click(preview)
  await screen.findByText('Current expiration')
  await user.click(extend)
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Extend trial' }),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The trial changed. Request another preview.',
  )
  expect(duration).toHaveValue('2')
  expect(extend).toBeDisabled()
  await user.click(preview)
  await screen.findByText('Current expiration')
  await user.click(extend)
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Extend trial' }),
  )
  expect(await screen.findByText('Trial coverage saved.')).toBeVisible()
  expect(confirmed).toEqual(
    [initialEnd, updatedEnd].map((expected_expires_at) => ({
      days: 2,
      branch_id: dashboardBranch,
      expected_expires_at,
    })),
  )
}, 20_000)
