import { render, screen, within } from '@testing-library/react'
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
