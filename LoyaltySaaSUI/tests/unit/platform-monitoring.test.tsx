import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { createMemoryRouter } from 'react-router'
import { beforeAll, expect, test } from 'vitest'
import { routes } from '@/app/router'
import { SessionApp } from '@/app/session-app'
import { AuthProvider } from '@/features/auth/provider'
import { defaults, writePreferences } from '@/features/preferences/preferences'
import { fixtureIdentity, problem } from '../fixtures/auth'
import {
  dashboard,
  dashboardBranch,
  dashboardMerchant,
  dashboardPayment,
} from '../fixtures/dashboard'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1'
const identity = fixtureIdentity()
const timestamp = '2026-12-24T10:00:00Z'
const row = {
  id: dashboardPayment,
  merchant_id: dashboardMerchant,
  merchant_name: 'Cedar Market',
  merchant_name_ar: 'سوق الأرز',
  merchant_name_en: 'Cedar Market',
  created_at: timestamp,
  updated_at: timestamp,
}
const page = <T,>(items: T[]) => ({
  items,
  page: 1,
  page_size: 20,
  total: items.length,
  total_pages: items.length ? 1 : 0,
})

beforeAll(async () => {
  await Promise.all([
    import('@/features/workspace/workspace-shell'),
    import('@/features/wallet-admin/page'),
    import('@/features/marketing-admin/page'),
  ])
}, 20_000)

function open(path: string) {
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  server.use(http.get(`${base}/auth/me`, () => HttpResponse.json(identity)))
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  return router
}

test('Wallet shows an already-queued conflict without leaking provider details and refreshes the job list', async () => {
  let requested = 0
  const filters: URLSearchParams[] = []
  server.use(
    http.get(`${base}/admin/wallet/summary`, () =>
      HttpResponse.json({
        ...dashboard['/admin/wallet/summary'],
        apple_records: 2,
        google_links: 2,
        google_reported_saved: 1,
        completed: 0,
      }),
    ),
    http.get(`${base}/admin/wallet/records`, () =>
      HttpResponse.json(
        page([
          {
            ...row,
            customer_id: dashboardBranch,
            provider: 'GOOGLE',
            observation: 'NOT_REPORTED',
            class_review: 'UNDER_REVIEW',
            save_link_generated: true,
          },
        ]),
      ),
    ),
    http.get(`${base}/admin/wallet/jobs`, ({ request }) => {
      filters.push(new URL(request.url).searchParams)
      return HttpResponse.json(
        page([
          {
            ...row,
            provider: 'GOOGLE',
            kind: 'OBJECT_SYNC',
            status: requested ? 'PENDING' : 'FAILED',
            attempts: 2,
            next_attempt_at: timestamp,
            can_retry: !requested,
            error: requested ? null : 'Internal provider payload',
          },
        ]),
      )
    }),
    http.post(`${base}/admin/wallet/jobs/${dashboardPayment}/retry`, () => {
      requested++
      return HttpResponse.json(problem('WALLET_RETRY_UNAVAILABLE'), { status: 409 })
    }),
  )
  const router = open('/admin/wallet?page=2')
  const user = userEvent.setup()
  expect(await screen.findByText('Class review · In review')).toBeVisible()
  await user.click(await screen.findByRole('button', { name: 'Update history' }))
  const table = await screen.findByRole('list', { name: 'Update jobs' }, { timeout: 4000 })
  expect(within(table).getByText('Wallet update failed.')).toBeVisible()
  expect(screen.queryByText('Internal provider payload')).toBeNull()
  await user.click(within(table).getByRole('button', { name: 'Try again' }))
  expect(requested).toBe(0)
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Try again' }),
  )
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(await within(table).findByText('Queued')).toBeVisible()
  expect(requested).toBe(1)
  expect(filters.at(-1)?.get('record_id')).toBe(dashboardPayment)
  expect(filters.at(-1)?.get('page')).toBe('1')
  expect(new URLSearchParams(router.state.location.search).get('view')).toBe('jobs')
  expect(within(table).queryByRole('button', { name: 'Try again' })).toBeNull()
})

test('Marketing preserves campaign detail errors separately and explains uncovered proximity', async () => {
  const campaign = {
    ...row,
    title: 'December rewards',
    target_type: 'BY_BRANCH',
    branch_name: 'North Branch',
    status: 'FAILED',
    scheduled_at: timestamp,
    recipients: 3,
    accepted: 1,
  }
  let failed = true
  server.use(
    http.get(`${base}/admin/marketing/summary`, () =>
      HttpResponse.json({ states: { FAILED: 1 }, merchant_daily_limit: 3, remaining_today: 1 }),
    ),
    http.get(`${base}/admin/marketing/campaigns`, () => HttpResponse.json(page([campaign]))),
    http.get(`${base}/admin/marketing/campaigns/${dashboardPayment}`, () =>
      failed
        ? new HttpResponse(null, { status: 500 })
        : HttpResponse.json({
            ...campaign,
            message: 'Legacy campaign text',
            message_ar: null,
            message_en: null,
            failed: 2,
            skipped: 0,
            error: 'PRIVATE_PAYLOAD',
            failure_counts: { PRIVATE_FAILURE: 2 },
          }),
    ),
    http.get(`${base}/admin/marketing/proximity`, () =>
      HttpResponse.json(
        page([
          {
            ...row,
            name: 'North Branch',
            has_coverage: false,
            requested_radius: 150,
            open_now: null,
            apple_available: false,
            google_available: false,
          },
        ]),
      ),
    ),
  )
  const router = open('/admin/marketing')
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'December rewards' }))
  const detail = await screen.findByRole('region', { name: 'Campaign details' })
  const retry = await within(detail).findByRole('button', { name: 'Try again' })
  expect(screen.getByText('Campaigns remaining today: 1 of 3')).toBeVisible()
  failed = false
  await user.click(retry)
  expect(await within(detail).findByText('Legacy campaign text')).toBeVisible()
  expect(within(detail).getAllByText(/The campaign operation could not complete/)).toHaveLength(2)
  expect(screen.queryByText('PRIVATE_PAYLOAD')).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Proximity settings' }))
  const table = await screen.findByRole('list', { name: 'Proximity settings' })
  expect(within(table).getByText('North Branch')).toBeVisible()
  expect(within(table).getByText('Uncovered')).toBeVisible()
  expect(within(table).getByText('Unavailable')).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Campaign details' })).toBeNull())
  expect(router.state.location.search).toBe('?view=proximity')
})
