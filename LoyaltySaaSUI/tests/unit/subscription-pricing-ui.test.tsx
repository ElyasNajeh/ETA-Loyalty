import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { createMemoryRouter } from 'react-router'
import { beforeAll, expect, test } from 'vitest'
import { routes } from '@/app/router'
import { SessionApp } from '@/app/session-app'
import { AuthProvider } from '@/features/auth/provider'
import { defaults, writePreferences } from '@/features/preferences/preferences'
import { fixtureIdentity, problem } from '../fixtures/auth'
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
  ])
}, 30_000)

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
