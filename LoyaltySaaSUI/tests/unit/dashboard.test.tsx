import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { createMemoryRouter } from 'react-router'
import { beforeAll, expect, test } from 'vitest'
import { routes } from '@/app/router'
import { AppProviders } from '@/app/providers'
import { SessionApp } from '@/app/session-app'
import { AuthProvider } from '@/features/auth/provider'
import Trend from '@/features/dashboard/charts'
import dashboardStrings from '@/features/dashboard/en.json'
import { defaults, writePreferences } from '@/features/preferences/preferences'
import { createI18n } from '@/i18n'
import { fixtureIdentity } from '../fixtures/auth'
import {
  dashboard,
  dashboardBranch,
  dashboardMerchant,
  dashboardPayment,
} from '../fixtures/dashboard'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1'
const admin = fixtureIdentity()

test('an empty chart stays empty and a sparse chart distinguishes a recorded zero from a missing value', async () => {
  const locale = createI18n('en')
  locale.addResourceBundle('en', 'translation', { dashboard: dashboardStrings }, true)
  writePreferences({ ...defaults, language: 'en' })
  const { rerender } = render(
    <AppProviders locale={locale}>
      <Trend series={[]} />
    </AppProviders>,
  )
  expect(screen.getByText(dashboardStrings.empty)).toBeVisible()
  rerender(
    <AppProviders locale={locale}>
      <Trend
        series={[
          {
            metric: 'visits',
            granularity: 'day',
            truncated: false,
            points: [{ bucket: '2026-12-24T10:00:00Z', value: 0 }],
          },
          { metric: 'redemptions', granularity: 'day', truncated: false, points: [] },
        ]}
      />
    </AppProviders>,
  )
  await userEvent.click(screen.getByText(dashboardStrings.values, { exact: true }))
  const cells = within(screen.getByRole('table')).getAllByRole('cell')
  expect(cells.map((cell) => cell.textContent)).toEqual(['0', '—'])
})

beforeAll(async () => {
  await Promise.all([
    import('@/features/dashboard/page'),
    import('@/features/dashboard/charts'),
    import('@/features/workspace/workspace-shell'),
  ])
}, 20_000)

function dashboardPage(path = '/admin') {
  writePreferences({ ...defaults, language: 'en' }, admin.id)
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  return router
}

test('dashboard keeps snapshots independent of reporting filters and supports partial failure recovery', async () => {
  const financeRequests: URLSearchParams[] = []
  const snapshotRequests: URLSearchParams[] = []
  let available = false
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(admin)),
    ...Object.entries(dashboard).map(([path, fixture]) =>
      http.get(`${base}${path}`, ({ request }) => {
        const params = new URL(request.url).searchParams
        if (path.endsWith('/coverage')) snapshotRequests.push(params)
        if (path.endsWith('/finance')) {
          financeRequests.push(params)
          if (!available) return new HttpResponse(null, { status: 500 })
        }
        return HttpResponse.json(fixture)
      }),
    ),
  )
  const user = userEvent.setup()
  const router = dashboardPage()
  expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeVisible()
  expect(financeRequests).toHaveLength(0)
  expect(snapshotRequests).toHaveLength(0)
  await user.click(
    within(screen.getByRole('navigation', { name: 'Dashboard' })).getByRole('link', {
      name: 'Subscriptions',
    }),
  )
  const coverage = screen.getByRole('region', { name: 'Branch subscriptions' })
  expect(await within(coverage).findByRole('link', { name: 'North Branch' })).toHaveAttribute(
    'href',
    `/admin/merchants/${dashboardMerchant}/subscription/branches/${dashboardBranch}`,
  )
  await user.click(screen.getByRole('link', { name: 'Revenue and payments' }))
  const finance = screen.getByRole('region', { name: 'Subscription finances' })
  expect(await within(finance).findByRole('button', { name: 'Try again' })).toBeVisible()

  available = true
  await user.click(within(finance).getByRole('button', { name: 'Try again' }))
  expect(await within(finance).findByRole('link', { name: 'Cedar Market' })).toHaveAttribute(
    'href',
    `/admin/payments?batch_id=${dashboardPayment}`,
  )
  expect(within(finance).getAllByText('$600.00')).not.toHaveLength(0)
  expect(within(finance).getByText('$300.00')).toBeVisible()
  expect(snapshotRequests.map(String)).toEqual([''])

  await user.selectOptions(screen.getByLabelText('Reporting period'), 'CUSTOM_RANGE')
  await user.click(screen.getByRole('button', { name: 'Apply dates' }))
  expect(screen.getByText(/Enter an ordered date range/)).toBeVisible()
  expect(screen.getByLabelText('Start date')).toHaveFocus()
  await user.type(screen.getByLabelText('Start date'), '2026-10-01')
  await user.type(screen.getByLabelText('End date'), '2026-10-31')
  await user.click(screen.getByRole('button', { name: 'Apply dates' }))
  await within(finance).findByRole('link', { name: 'Cedar Market' })
  expect(financeRequests.at(-1)?.get('start_date')).toBe('2026-10-01')
  expect(new URLSearchParams(router.state.location.search).get('end_date')).toBe('2026-10-31')
  expect(snapshotRequests.map(String)).toEqual([''])
  await user.selectOptions(screen.getByLabelText('Reporting period'), 'LAST_90_DAYS')
  await within(finance).findByRole('link', { name: 'Cedar Market' })
  expect(financeRequests.at(-1)?.get('preset')).toBe('LAST_90_DAYS')
  expect(new URLSearchParams(router.state.location.search).get('tab')).toBe('revenue')
  await user.click(screen.getByRole('link', { name: 'Loyalty activity' }))
  expect(await screen.findByText('9,007,199,254,740,993')).toBeVisible()
  await user.click(
    within(screen.getByRole('navigation', { name: 'Dashboard' })).getByRole('link', {
      name: 'Subscriptions',
    }),
  )
  expect(await screen.findByRole('link', { name: 'North Branch' })).toBeVisible()
  expect(screen.getByLabelText('Reporting period')).toHaveValue('LAST_90_DAYS')
  await user.click(screen.getByRole('link', { name: 'Wallet and marketing' }))
  expect(await screen.findByRole('link', { name: /failed/i })).toBeTruthy()
  expect(await screen.findByText('Current operational status')).toBeVisible()
  expect(screen.getByLabelText('Reporting period')).toHaveValue('LAST_90_DAYS')
  expect(snapshotRequests.map(String)).toEqual([''])
}, 20_000)
