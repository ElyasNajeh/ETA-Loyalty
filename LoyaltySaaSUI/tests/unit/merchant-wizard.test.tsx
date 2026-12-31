import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { createMemoryRouter } from 'react-router'
import { beforeAll, expect, test } from 'vitest'
import { routes } from '@/app/router'
import { SessionApp } from '@/app/session-app'
import { AuthProvider } from '@/features/auth/provider'
import { defaults, writePreferences } from '@/features/preferences/preferences'
import { fixtureIdentity } from '../fixtures/auth'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1'

beforeAll(async () => {
  await Promise.all([
    import('@/features/workspace/workspace-shell'),
    import('@/features/merchants/management-layout'),
    import('@/features/merchants/wizard-page'),
  ])
}, 15_000)

test('wizard preserves overrides and submits one complete payload after explicit review', async () => {
  const identity = fixtureIdentity('SUPER_ADMIN')
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  let submissions = 0
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.get(`${base}/translation-assistance`, () => HttpResponse.json({ enabled: false })),
    http.post(`${base}/merchants`, async ({ request }) => {
      submissions++
      expect(await request.json()).toMatchObject({
        name_en: 'Book Store',
        slug: 'book-shop',
        owner: { username: 'fixture-owner', email: 'fixture@example.com' },
        first_branch: { name_en: 'Old Town', working_hours: null, latitude: null, longitude: null },
      })
      return HttpResponse.json(
        {
          id: '29903c88-88ed-4afd-a0d9-73c3e8ab0fa1',
          owner: { id: '12903c88-88ed-4afd-a0d9-73c3e8ab0fa1' },
          first_branch: { id: '92903c88-88ed-4afd-a0d9-73c3e8ab0fa1' },
        },
        { status: 201 },
      )
    }),
  )
  const router = createMemoryRouter(routes, { initialEntries: ['/admin/merchants/new'] })
  const user = userEvent.setup()
  render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  const english = await screen.findByRole(
    'textbox',
    { name: /Name in English/ },
    { timeout: 15_000 },
  )
  await user.type(english, 'Local Books')
  const slug = screen.getByRole('textbox', { name: /Merchant slug/ })
  expect(slug).toHaveValue('local-books')
  await user.clear(slug)
  await user.type(slug, 'book-shop')
  await user.clear(english)
  await user.type(english, 'Book Store')
  expect(slug).toHaveValue('book-shop')
  await user.type(screen.getByRole('textbox', { name: /Name in Arabic/ }), 'مكتبة')
  await user.type(screen.getByRole('textbox', { name: /Business type in English/ }), 'Retail')
  await user.type(screen.getByRole('textbox', { name: /Business type in Arabic/ }), 'تجزئة')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  await user.type(await screen.findByRole('textbox', { name: /Full name/ }), 'Fixture Owner')
  await user.type(screen.getByRole('textbox', { name: /Username/ }), 'fixture-owner')
  await user.type(screen.getByRole('textbox', { name: /^Email/ }), 'fixture@example.com')
  await user.type(screen.getByLabelText(/^Password/), 'fixture owner password')
  await user.type(screen.getByLabelText(/^Confirm new password/), 'fixture owner password')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  const progress = within(screen.getByRole('list', { name: 'Merchant setup progress' }))
  expect(progress.getByRole('button', { name: /Merchant Owner/ })).toBeVisible()
  await user.type(await screen.findByRole('textbox', { name: /Name in English/ }), 'Old Town')
  await user.type(screen.getByRole('textbox', { name: /Name in Arabic/ }), 'البلدة القديمة')
  await user.type(screen.getByRole('textbox', { name: /Address in English/ }), 'Market Street')
  await user.type(screen.getByRole('textbox', { name: /Address in Arabic/ }), 'شارع السوق')
  await user.click(screen.getByRole('button', { name: 'Review details' }))
  expect(submissions).toBe(0)
  await user.click(await screen.findByRole('button', { name: 'Create merchant' }))
  expect(await screen.findByRole('heading', { name: 'Merchant created' })).toBeVisible()
  expect(submissions).toBe(1)
}, 30_000)

test('merchant list corrects out-of-range URL state and retries a rejected status change', async () => {
  const identity = fixtureIdentity('SUPER_ADMIN')
  const id = '29903c88-88ed-4afd-a0d9-73c3e8ab0fa1'
  const row = {
    id,
    name: 'Cedar Market',
    slug: 'cedar-market',
    business_type: 'Retail',
    is_active: true,
    logo: null,
    email: 'shop@example.test',
    phone: '+970599123456',
    created_at: '2026-04-11T12:00:00Z',
    updated_at: '2026-04-11T12:00:00Z',
  }
  let attempts = 0
  const calls: URLSearchParams[] = []
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.get(`${base}/merchants`, ({ request }) => {
      const params = new URL(request.url).searchParams
      calls.push(params)
      const page = Number(params.get('page'))
      const filtered = params.get('search') === 'missing'
      return HttpResponse.json({
        items: page === 1 && !filtered ? [row] : [],
        total: filtered ? 0 : 1,
        page,
        page_size: 20,
        total_pages: filtered ? 0 : 1,
      })
    }),
    http.put(`${base}/merchants/${id}/status`, async ({ request }) => {
      expect(await request.json()).toEqual({ is_active: false })
      if (++attempts === 1) return HttpResponse.json({ code: 'CONFLICT' }, { status: 409 })
      row.is_active = false
      return HttpResponse.json(row)
    }),
  )
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  const router = createMemoryRouter(routes, {
    initialEntries: ['/admin/merchants?page=8&sort_by=name&is_active=true'],
  })
  render(
    <AuthProvider>
      <SessionApp router={router} />
    </AuthProvider>,
  )
  const user = userEvent.setup()
  expect(await screen.findByRole('link', { name: 'Cedar Market' })).toBeVisible()
  expect(calls.map((call) => call.get('page')).slice(0, 2)).toEqual(['8', '1'])
  expect(calls[1]?.get('sort_language')).toBe('en')
  expect(calls[1]?.get('is_active')).toBe('true')
  await waitFor(() =>
    expect(new URLSearchParams(router.state.location.search).get('page')).toBe('1'),
  )

  for (const attempt of [1, 2]) {
    await user.click(screen.getByRole('button', { name: /^Deactivate$/ }))
    const confirm = within(await screen.findByRole('alertdialog'))
    expect(attempts).toBe(attempt - 1)
    await user.click(confirm.getByRole('button', { name: 'Deactivate' }))
    if (attempt === 1) expect(await screen.findByRole('alert')).toHaveTextContent(/conflict/)
  }
  expect(await screen.findByRole('button', { name: /^Activate$/ })).toBeVisible()
  const search = screen.getByRole('searchbox', { name: 'Search by name or keyword' })
  await user.type(search, 'missing')
  await waitFor(() => expect(calls.at(-1)?.get('search')).toBe('missing'))
  expect(screen.queryByRole('link', { name: 'Cedar Market' })).not.toBeInTheDocument()
  expect(attempts).toBe(2)
}, 15_000)
