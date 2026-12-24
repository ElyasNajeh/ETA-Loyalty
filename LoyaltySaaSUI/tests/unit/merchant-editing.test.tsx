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
import { dashboardBranch, dashboardMerchant } from '../fixtures/dashboard'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1'
const path = `/admin/merchants/${dashboardMerchant}`
const api = `${base}/merchants/${dashboardMerchant}`
const merchant = {
  id: dashboardMerchant,
  name: 'Cedar Market',
  name_en: 'Cedar Market',
  name_ar: 'سوق الأرز',
  business_type_ar: 'بقالة',
  business_type_en: 'Grocery',
  business_type: 'Grocery',
  slug: 'cedar-market',
  email: null,
  phone: null,
  logo: null,
  is_active: true,
}

beforeAll(async () => {
  await Promise.all([
    import('@/features/workspace/workspace-shell'),
    import('@/features/merchants/edit-pages'),
    import('@/features/merchants/owner-page'),
    import('@/features/merchants/wizard-page'),
  ])
}, 20_000)

function open(suffix: string) {
  const user = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en' }, user.id)
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(user)),
    http.get(api, () => HttpResponse.json(merchant)),
    http.get(`${base}/translation-assistance`, () => HttpResponse.json({ enabled: false })),
  )
  render(
    <AuthProvider>
      <SessionApp router={createMemoryRouter(routes, { initialEntries: [`${path}${suffix}`] })} />
    </AuthProvider>,
  )
}

test('merchant creation keeps all three drafts after a conflict and submits the corrected record atomically', async () => {
  const identity = fixtureIdentity()
  writePreferences({ ...defaults, language: 'en' }, identity.id)
  const submissions: unknown[] = []
  server.use(
    http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
    http.get(`${base}/translation-assistance`, () => HttpResponse.json({ enabled: false })),
    http.post(`${base}/merchants`, async ({ request }) => {
      submissions.push(await request.json())
      if (submissions.length === 1)
        return HttpResponse.json(problem('EMAIL_IN_USE'), { status: 409 })
      return HttpResponse.json(
        {
          ...merchant,
          owner: { id: 'b74f7384-91b0-4053-a4fb-be70260f9968' },
          first_branch: { id: dashboardBranch, name_en: 'Central Branch' },
        },
        { status: 201 },
      )
    }),
  )
  render(
    <AuthProvider>
      <SessionApp
        router={createMemoryRouter(routes, { initialEntries: ['/admin/merchants/new'] })}
      />
    </AuthProvider>,
  )
  const user = userEvent.setup()
  const draftName = 'Cedar Market Outlet'
  const arabicName = 'أسواق الأرز'
  const english = await screen.findByRole('textbox', { name: /Name in English/ })
  const arabic = screen.getByRole('textbox', { name: /Name in Arabic/ })
  const advance = () => user.click(screen.getByRole('button', { name: 'Continue' }))
  await advance()
  expect(arabic).toHaveFocus()
  await user.type(arabic, arabicName)
  await user.type(english, 'Cedar Market')
  const slug = screen.getByRole('textbox', { name: /Merchant slug/ })
  expect(slug).toHaveValue('cedar-market')
  await user.clear(slug)
  await user.type(slug, 'manual-cedar')
  await user.type(english, ' Outlet')
  expect(slug).toHaveValue('manual-cedar')
  await user.click(screen.getByRole('button', { name: 'Generate from English name' }))
  expect(slug).toHaveValue('cedar-market-outlet')
  await user.type(screen.getByRole('textbox', { name: /Business type in Arabic/ }), 'تجزئة')
  await user.type(screen.getByRole('textbox', { name: /Business type in English/ }), 'Retail')
  await advance()
  const email = () => screen.getByRole('textbox', { name: /^Email/ })
  await user.type(screen.getByRole('textbox', { name: /Full name/ }), 'Fixture Owner')
  await user.type(screen.getByRole('textbox', { name: /Username/ }), 'cedar-owner')
  await user.type(email(), 'taken@example.test')
  await user.type(
    screen.getByLabelText(/^Password/, { selector: 'input' }),
    'disposable-owner-secret',
  )
  await user.type(
    screen.getByLabelText(/^Confirm new password/, { selector: 'input' }),
    'disposable-owner-secret',
  )
  await advance()
  await user.type(screen.getByRole('textbox', { name: /Name in Arabic/ }), 'الفرع المركزي')
  await user.type(screen.getByRole('textbox', { name: /Name in English/ }), 'Central Branch')
  await user.type(screen.getByRole('textbox', { name: /Address in Arabic/ }), 'شارع البلدية')
  await user.type(screen.getByRole('textbox', { name: /Address in English/ }), 'City Hall Street')
  const review = () => user.click(screen.getByRole('button', { name: 'Review details' }))
  const save = () => user.click(screen.getByRole('button', { name: 'Create merchant' }))
  await review()
  expect(screen.queryByText('disposable-owner-secret')).toBeNull()
  expect(submissions).toEqual([])
  await save()
  expect(await screen.findByText('This email address is already in use.')).toBeVisible()
  expect(email()).toHaveAttribute('aria-invalid', 'true')
  await user.clear(email())
  await user.type(email(), 'cedar@example.test')
  await advance()
  expect(screen.getByRole('textbox', { name: /Name in English/ })).toHaveValue('Central Branch')
  await review()
  await save()
  expect(await screen.findByRole('link', { name: 'View details' })).toHaveAttribute('href', path)
  expect(submissions).toHaveLength(2)
  expect(submissions[1]).toMatchObject({
    name_ar: arabicName,
    name_en: draftName,
    slug: 'cedar-market-outlet',
    owner: { username: 'cedar-owner', email: 'cedar@example.test' },
    first_branch: { name_en: 'Central Branch', address_en: 'City Hall Street' },
  })
  expect(submissions[1]).not.toHaveProperty('owner.confirmation')
}, 20_000)

test('a merchant slug conflict keeps the bilingual draft and retries only changed fields', async () => {
  const edits: unknown[] = []
  server.use(
    http.patch(api, async ({ request }) => {
      edits.push(await request.json())
      return edits.length === 1
        ? HttpResponse.json(problem('MERCHANT_SLUG_IN_USE'), { status: 409 })
        : HttpResponse.json({
            ...merchant,
            name: 'Cedar Market West',
            name_en: 'Cedar Market West',
            slug: 'cedar-west',
          })
    }),
  )
  open('/edit')
  const user = userEvent.setup()
  const slug = await screen.findByRole('textbox', { name: /Merchant slug/ })
  const english = screen.getByRole('textbox', { name: /Name in English/ })
  await user.clear(english)
  await user.type(english, 'Cedar Market West')
  await user.clear(slug)
  await user.type(slug, 'taken-slug')
  const save = screen.getByRole('button', { name: 'Save changes' })
  await user.click(save)
  expect(await screen.findByText('This merchant slug is already in use.')).toBeVisible()
  expect(slug).toHaveFocus()
  expect(english).toHaveValue('Cedar Market West')
  await user.clear(slug)
  await user.type(slug, 'cedar-west')
  await user.click(save)
  await waitFor(() => expect(save).toBeDisabled())
  expect(edits).toEqual([
    { name_ar: merchant.name_ar, name_en: 'Cedar Market West', slug: 'taken-slug' },
    { name_ar: merchant.name_ar, name_en: 'Cedar Market West', slug: 'cedar-west' },
  ])
})

test('branch address editing and administrative disabling use separate requests and confirmation', async () => {
  let branch = {
    id: dashboardBranch,
    merchant_id: dashboardMerchant,
    name: 'North Branch',
    name_en: 'North Branch',
    name_ar: 'الفرع الشمالي',
    address: 'Main Street',
    address_en: 'Main Street',
    address_ar: 'الشارع الرئيسي',
    phone: null,
    latitude: null,
    longitude: null,
    working_hours: null,
    is_active: true,
  }
  const mutations: unknown[] = []
  server.use(
    http.get(`${api}/branches/${dashboardBranch}`, () => HttpResponse.json(branch)),
    http.patch(`${api}/branches/${dashboardBranch}`, async ({ request }) => {
      mutations.push(await request.json())
      branch = { ...branch, address: 'New Street', address_en: 'New Street' }
      return HttpResponse.json(branch)
    }),
    http.put(`${api}/branches/${dashboardBranch}/status`, async ({ request }) => {
      mutations.push(await request.json())
      branch = { ...branch, is_active: false }
      return HttpResponse.json(branch)
    }),
  )
  open(`/branches/${dashboardBranch}/edit`)
  const user = userEvent.setup()
  const address = await screen.findByRole('textbox', { name: /Address in English/ })
  await user.clear(address)
  await user.type(address, 'New Street')
  const save = screen.getByRole('button', { name: 'Save changes' })
  await user.click(save)
  await waitFor(() => expect(save).toBeDisabled())
  expect(address).toHaveValue('New Street')
  await user.click(screen.getByRole('button', { name: 'Deactivate' }))
  const addressEdit = { address_ar: branch.address_ar, address_en: 'New Street' }
  expect(mutations).toEqual([addressEdit])
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Deactivate' }),
  )
  expect(await screen.findByRole('button', { name: 'Activate' })).toBeVisible()
  expect(mutations).toEqual([addressEdit, { is_active: false }])
})

test('the Super Admin owner form handles an email conflict before the separately confirmed reset', async () => {
  const owner = {
    id: dashboardBranch,
    merchant_id: dashboardMerchant,
    full_name: 'Recorded Owner',
    username: 'owner-fixture',
    email: 'owner@example.test',
    is_active: true,
    created_at: '2026-12-24T10:00:00Z',
  }
  let changed = 0
  let resets = 0
  server.use(
    http.get(`${api}/owner`, () => HttpResponse.json(owner)),
    http.patch(`${base}/merchant-owners/${owner.id}`, async ({ request }) => {
      changed++
      const update = await request.json()
      expect(update).toMatchObject({ full_name: 'Recorded Owner', username: 'owner-fixture' })
      return changed === 1
        ? HttpResponse.json(problem('EMAIL_IN_USE'), { status: 409 })
        : HttpResponse.json({ ...owner, email: 'updated@example.test' })
    }),
    http.put(`${base}/merchant-owners/${owner.id}/password`, async ({ request }) => {
      const body = await request.json()
      expect(Object.keys(body ?? {})).toEqual(expect.arrayContaining(['new_password']))
      return new HttpResponse(null, { status: ++resets === 1 ? 503 : 204 })
    }),
  )
  open('/owner')
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Edit owner information' }))
  const email = screen.getByRole('textbox', { name: /Email/ })
  const save = screen.getByRole('button', { name: 'Save changes' })
  await user.clear(email)
  await user.type(email, 'taken@example.test')
  await user.click(save)
  expect(await screen.findByText('This email address is already in use.')).toBeVisible()
  expect(email).toHaveFocus()
  await user.clear(email)
  await user.type(email, 'updated@example.test')
  await user.click(save)
  expect(await screen.findByText('updated@example.test')).toBeVisible()

  const reset = { name: 'Reset owner password' }
  await user.click(screen.getByRole('button', reset))
  const password = screen.getByLabelText(/^New password/, { selector: 'input' })
  const confirmation = screen.getByLabelText(/Confirm new password/, { selector: 'input' })
  const fixturePassword = 'Disposable owner fixture 0404!'
  await user.type(password, fixturePassword)
  await user.type(confirmation, fixturePassword)
  await user.click(screen.getByRole('button', reset))
  expect(resets).toBe(0)
  await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', reset))
  expect(await screen.findByRole('alert')).toHaveTextContent('temporarily unavailable')
  expect(password).toHaveValue(fixturePassword)
  await user.click(screen.getByRole('button', reset))
  await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', reset))
  expect(await screen.findByText('updated@example.test')).toBeVisible()
  expect(resets).toBe(2)
})
