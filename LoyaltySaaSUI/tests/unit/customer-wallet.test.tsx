import { focusManager } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { beforeAll, expect, test, vi } from 'vitest'
import { AppProviders } from '@/app/providers'
import { routes } from '@/app/router'
import { createI18n } from '@/i18n'
import { defaults, writePreferences } from '@/features/preferences/preferences'
import { problem } from '../fixtures/auth'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1/public'

beforeAll(async () => {
  await import('@/features/customer-wallet/page')
}, 15_000)

test('wallet recovery keeps the proof out of the URL and supports retry after an outage', async () => {
  const token = 'a'.repeat(43)
  const original = window.location.pathname
  const requests: unknown[] = []
  window.history.replaceState(null, '', `/recover#token=${token}`)
  writePreferences({ ...defaults, language: 'en' })
  server.use(
    http.post(`${base}/customers/recovery/consume`, async ({ request }) => {
      requests.push(await request.json())
      return new HttpResponse(null, { status: requests.length === 1 ? 503 : 204 })
    }),
    http.get(`${base}/customers/wallet-session`, () =>
      HttpResponse.json({
        merchant_slug: 'cedar-market',
        merchant_name: 'Cedar Market',
        points: '125',
        qr_code_data_uri: 'data:image/png;base64,AA==',
      }),
    ),
    http.get(`${base}/wallet/capabilities`, () =>
      HttpResponse.json({ apple_available: false, google_available: false }),
    ),
  )
  try {
    render(
      <AppProviders locale={createI18n('en')}>
        <RouterProvider router={createMemoryRouter(routes, { initialEntries: ['/recover'] })} />
      </AppProviders>,
    )
    const user = userEvent.setup()
    const proceed = await screen.findByRole('button', { name: 'Continue to your card' })
    await waitFor(() => expect(window.location.hash).toBe(''))
    expect(requests).toEqual([])
    await user.click(proceed)
    expect(await screen.findByRole('alert')).toHaveTextContent('temporarily unavailable')
    await user.click(proceed)
    expect(requests).toEqual([{ token }, { token }])
    await user.click(await screen.findByRole('link', { name: 'Your loyalty card' }))
    await user.click(await screen.findByRole('button', { name: 'Continue to your card' }))
    expect(await screen.findByText('Wallet cards are temporarily unavailable.')).toBeVisible()
    expect(screen.getByText('Points balance: 125')).toBeVisible()
    expect(screen.getByRole('img', { name: 'Loyalty card QR code' })).toBeVisible()
    expect(screen.queryByRole('button', { name: /Add to .* Wallet/ })).not.toBeInTheDocument()
  } finally {
    window.history.replaceState(null, '', original)
  }
})

test('Wallet rewards page uses server pagination and retains legacy names and point precision', async () => {
  const requests: string[] = []
  writePreferences({ ...defaults, language: 'en' })
  server.use(
    http.get(`${base}/merchants/cedar-market/program`, () =>
      HttpResponse.json({
        name: 'Cedar Market',
        has_logo: false,
        program_type: 'POINTS',
        currency: 'ILS',
        earning_mode: 'VISIT_BASED',
        points_per_rule: 2,
        purchase_amount_per_rule: '10.00',
        minimum_purchase_amount: '0.00',
        maximum_points_per_transaction: null,
        allow_cross_branch_redemption: false,
        branches: {
          items: [
            {
              name: 'Central Shop',
              address: 'Market Street',
              working_hours: { mon: [{ opens: '17:00', closes: '01:00' }] },
            },
          ],
          total_pages: 1,
        },
      }),
    ),
    http.get(`${base}/merchants/cedar-market/rewards`, ({ request }) => {
      const page = new URL(request.url).searchParams.get('page') ?? '1'
      requests.push(page)
      return HttpResponse.json({
        items:
          page === '1'
            ? [
                {
                  name: 'Legacy reward',
                  description: 'In-store gift',
                  points_required: '9007199254740993',
                },
              ]
            : [],
        page: Number(page),
        page_size: 20,
        total: 21,
        total_pages: 2,
      })
    }),
  )
  const router = createMemoryRouter(routes, { initialEntries: ['/rewards/cedar-market'] })
  render(
    <AppProviders locale={createI18n('en')}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
  expect(await screen.findByRole('heading', { name: 'Legacy reward' })).toBeVisible()
  expect(screen.getByText('In-store gift')).toBeVisible()
  expect(await screen.findByRole('heading', { name: 'Cedar Market' })).toBeVisible()
  expect(screen.getByText('17:00–01:00 (next day)')).toBeVisible()
  expect(screen.getByText('Points required: 9,007,199,254,740,993')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Next' }))
  expect(await screen.findByText('There are no available rewards.')).toBeVisible()
  expect(router.state.location.search).toBe('?page=2')
  expect(requests).toEqual(['1', '2'])
})

test('a missing Wallet proof directs the customer to assisted recovery', async () => {
  writePreferences({ ...defaults, language: 'en' })
  server.use(
    http.get(`${base}/customers/wallet-session`, () => new HttpResponse(null, { status: 401 })),
  )
  render(
    <AppProviders locale={createI18n('en')}>
      <RouterProvider router={createMemoryRouter(routes, { initialEntries: ['/wallet'] })} />
    </AppProviders>,
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Continue to your card' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Ask the merchant for a recovery link to open your card.',
  )
})

test('an Android device gets the Google badge by default and can correct the platform during class review', async () => {
  const agent = vi
    .spyOn(window.navigator, 'userAgent', 'get')
    .mockReturnValue('Mozilla/5.0 (Linux; Android 15)')
  writePreferences({ ...defaults, language: 'en' })
  let requests = 0
  server.use(
    http.get(`${base}/customers/wallet-session`, () =>
      HttpResponse.json({
        merchant_slug: 'cedar-market',
        merchant_name: 'Cedar Market',
        points: '0',
        promotional_consent: false,
        qr_code_data_uri: 'data:image/png;base64,AA==',
      }),
    ),
    http.get(`${base}/wallet/capabilities`, () =>
      HttpResponse.json({ apple_available: true, google_available: true }),
    ),
    http.post(`${base}/customers/google-wallet/cedar-market`, () =>
      HttpResponse.json(
        problem(++requests === 1 ? 'GOOGLE_CLASS_REVIEW_REQUIRED' : 'GOOGLE_CLASS_REJECTED'),
        { status: 409 },
      ),
    ),
  )
  try {
    render(
      <AppProviders locale={createI18n('en')}>
        <RouterProvider router={createMemoryRouter(routes, { initialEntries: ['/wallet'] })} />
      </AppProviders>,
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Continue to your card' }))
    const platform = await screen.findByRole('combobox', { name: 'Device for Wallet' })
    expect(platform).toHaveValue('google')
    expect(screen.queryByRole('button', { name: 'Add to Apple Wallet' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Add to Google Wallet' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('still being prepared')
    await user.click(screen.getByRole('button', { name: 'Add to Google Wallet' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This card is currently unavailable in Google Wallet.',
    )
    expect(screen.getByRole('alert')).not.toHaveTextContent('GOOGLE_CLASS_REJECTED')
    await user.selectOptions(platform, 'apple')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(
      screen.getByRole('button', { name: 'Add to Apple Wallet' }).closest('form'),
    ).toHaveAttribute('action', '/api/v1/public/customers/apple-wallet/cedar-market')
    expect(screen.getByText('Points balance: 0')).toBeVisible()
  } finally {
    agent.mockRestore()
  }
})

test('a recoverable withdrawal error keeps consent status and the card usable until withdrawal succeeds', async () => {
  writePreferences({ ...defaults, language: 'en' })
  let withdrawals = 0
  server.use(
    http.get(`${base}/customers/wallet-session`, () =>
      HttpResponse.json({
        merchant_slug: 'cedar-market',
        merchant_name: 'Cedar Market',
        points: '5',
        promotional_consent: true,
        qr_code_data_uri: 'data:image/png;base64,AA==',
      }),
    ),
    http.get(`${base}/wallet/capabilities`, () =>
      HttpResponse.json({ apple_available: false, google_available: false }),
    ),
    http.delete(`${base}/customers/wallet-session/promotional-consent`, async ({ request }) => {
      expect(await request.text()).toBe('')
      return ++withdrawals === 1
        ? HttpResponse.json(problem('SERVICE_UNAVAILABLE'), { status: 503 })
        : new HttpResponse(null, { status: 204 })
    }),
  )
  render(
    <AppProviders locale={createI18n('en')}>
      <RouterProvider router={createMemoryRouter(routes, { initialEntries: ['/wallet'] })} />
    </AppProviders>,
  )
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Continue to your card' }))
  const withdraw = await screen.findByRole('button', { name: 'Turn off promotional updates' })
  await user.click(withdraw)
  expect(await screen.findByRole('alert')).toHaveTextContent('temporarily unavailable')
  expect(screen.getByText('Points balance: 5')).toBeVisible()
  await user.click(withdraw)
  expect(await screen.findByText('Promotional updates have been turned off.')).toBeVisible()
  expect(screen.getByText('Points balance: 5')).toBeVisible()
  expect(withdrawals).toBe(2)
})

test('enrollment retains the customer draft after invalid input and keeps the card usable if Google returns an unsafe target', async () => {
  const code = 'a'.repeat(32)
  const enrollment = `${base}/customers/enroll/${code}`
  const attempts: unknown[] = []
  let saves = 0
  writePreferences({ ...defaults, language: 'en' })
  server.use(
    http.get(enrollment, () =>
      HttpResponse.json({
        merchant_name: 'Cedar Market',
        branch_name: 'Main branch',
        consent_version: 'promotional-v1',
      }),
    ),
    http.post(enrollment, async ({ request }) => {
      attempts.push(await request.json())
      if (attempts.length === 1)
        return HttpResponse.json(
          problem('VALIDATION_ERROR', [{ field: 'phone', code: 'INVALID_FIELD' }]),
          { status: 422 },
        )
      return new HttpResponse(null, { status: 204 })
    }),
    http.get(`${base}/customers/wallet-session`, () =>
      HttpResponse.json({
        merchant_slug: 'cedar-market',
        merchant_name: 'Cedar Market',
        points: '25',
        qr_code_data_uri: 'data:image/png;base64,AA==',
      }),
    ),
    http.get(`${base}/wallet/capabilities`, () =>
      HttpResponse.json({ apple_available: false, google_available: true }),
    ),
    http.post(`${base}/customers/google-wallet/cedar-market`, () => {
      saves += 1
      return HttpResponse.json({ save_url: 'https://pay.google.com.example.test/gp/v/save/a.b.c' })
    }),
  )
  const path = `/enroll/${code}`
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <AppProviders locale={createI18n('en')}>
      <RouterProvider router={router} />
    </AppProviders>,
  )
  const user = userEvent.setup()
  const name = await screen.findByRole('textbox', { name: /Full name/ })
  const phone = screen.getByRole('textbox', { name: /Phone number/ })
  const join = screen.getByRole('button', { name: 'Join program' })
  await user.click(join)
  expect(name).toHaveFocus()
  expect(attempts).toEqual([])
  await user.type(name, 'Fixture Customer')
  await user.type(phone, '+12345678901')
  const day = screen.getByRole('textbox', { name: 'Day' })
  const month = screen.getByRole('textbox', { name: 'Month' })
  const year = screen.getByRole('textbox', { name: 'Year' })
  fireEvent.change(day, { target: { value: '31' } })
  fireEvent.change(month, { target: { value: '12' } })
  fireEvent.change(year, { target: { value: '9999' } })
  await user.click(join)
  expect(screen.getByText('Enter a valid date of birth on or before today.')).toBeVisible()
  expect(attempts).toEqual([])
  fireEvent.change(day, { target: { value: '29' } })
  fireEvent.change(month, { target: { value: '02' } })
  fireEvent.change(year, { target: { value: '2004' } })
  expect(screen.getByRole('checkbox')).not.toBeChecked()
  await user.click(join)
  await screen.findByText('Check the value entered in this field.')
  expect(name).toHaveValue('Fixture Customer')
  expect(phone).toHaveValue('+12345678901')
  await user.clear(phone)
  await user.type(phone, '+970590000000')
  await user.click(join)
  await user.click(await screen.findByRole('button', { name: 'Continue to your card' }))
  await user.selectOptions(
    await screen.findByRole('combobox', { name: 'Device for Wallet' }),
    'google',
  )
  const google = await screen.findByRole('button', { name: 'Add to Google Wallet' })
  await user.click(google)
  expect(await screen.findByRole('alert')).toHaveTextContent('Your card could not be opened')
  expect(google).toBeEnabled()
  expect(screen.getByText('Points balance: 25')).toBeVisible()
  expect(router.state.location.pathname).toBe(path)
  expect(saves).toBe(1)
  expect(attempts).toEqual([
    {
      full_name: 'Fixture Customer',
      phone: '+12345678901',
      date_of_birth: '2004-02-29',
      promotional_consent: false,
      consent_language: 'en',
      consent_version: 'promotional-v1',
    },
    {
      full_name: 'Fixture Customer',
      phone: '+970590000000',
      date_of_birth: '2004-02-29',
      promotional_consent: false,
      consent_language: 'en',
      consent_version: 'promotional-v1',
    },
  ])
}, 20_000)

test('stamp wallet displays the full balance and bounds reward grids for large thresholds', async () => {
  writePreferences({ ...defaults, language: 'en' })
  server.use(
    http.get(`${base}/customers/wallet-session`, () =>
      HttpResponse.json({
        merchant_slug: 'cedar-market',
        merchant_name: 'Cedar Market',
        program_type: 'STAMPS',
        points: '13',
        promotional_consent: false,
        qr_code_data_uri: 'data:image/png;base64,AA==',
      }),
    ),
    http.get(`${base}/wallet/capabilities`, () =>
      HttpResponse.json({ apple_available: false, google_available: false }),
    ),
    http.get(`${base}/customers/wallet-session/rewards`, () =>
      HttpResponse.json({
        program_type: 'STAMPS',
        redeemable_balance: 13,
        rewards: {
          items: [
            {
              id: 'small',
              name: 'Coffee',
              program_type: 'STAMPS',
              points_required: 10,
              remaining_points: 0,
              eligible: true,
            },
            {
              id: 'large',
              name: 'Catering',
              program_type: 'STAMPS',
              points_required: '9007199254740993',
              remaining_points: '9007199254740980',
              eligible: false,
            },
          ],
          total: 2,
          total_pages: 1,
          page: 1,
          page_size: 20,
        },
      }),
    ),
  )
  render(
    <AppProviders locale={createI18n('en')}>
      <RouterProvider router={createMemoryRouter(routes, { initialEntries: ['/wallet'] })} />
    </AppProviders>,
  )
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Continue to your card' }))
  expect(await screen.findByText('Stamp balance: 13')).toBeVisible()
  expect(screen.getByRole('link', { name: 'Loyalty Program & Rewards' })).toHaveAttribute(
    'href',
    '/rewards/cedar-market',
  )
  await user.click(screen.getByRole('button', { name: 'Available rewards' }))
  expect(await screen.findByText('13 stamps collected · reward at 10')).toBeVisible()
  expect(screen.getByText('3 stamps would remain after redemption.')).toBeVisible()
  expect(screen.getByText('13 stamps collected · reward at 9,007,199,254,740,993')).toBeVisible()
})

test('the private card copies its code, refreshes its unit on return, and hides revoked proof', async () => {
  const code = 'a1'.repeat(16)
  let current: { program_type: 'POINTS' | 'STAMPS'; points: string } | undefined = {
    program_type: 'POINTS',
    points: '4',
  }
  writePreferences({ ...defaults, language: 'en' })
  server.use(
    http.get(`${base}/customers/wallet-session`, () =>
      current
        ? HttpResponse.json({
            merchant_slug: 'cedar-market',
            merchant_name: 'Cedar Market',
            loyalty_code: code,
            qr_code_data_uri: 'data:image/png;base64,AA==',
            promotional_consent: false,
            ...current,
          })
        : HttpResponse.json(problem('CUSTOMER_PROOF_REQUIRED'), { status: 401 }),
    ),
    http.get(`${base}/wallet/capabilities`, () =>
      HttpResponse.json({ apple_available: false, google_available: false }),
    ),
  )
  render(
    <AppProviders locale={createI18n('en')}>
      <RouterProvider router={createMemoryRouter(routes, { initialEntries: ['/wallet'] })} />
    </AppProviders>,
  )
  const user = userEvent.setup()
  try {
    await user.click(await screen.findByRole('button', { name: 'Continue to your card' }))
    expect(await screen.findByText('Points balance: 4')).toBeVisible()
    const copy = screen.getByRole('button', { name: 'Copy customer card code' })
    await user.click(copy)
    expect(await navigator.clipboard.readText()).toBe(code)
    const blocked = vi
      .spyOn(navigator.clipboard, 'writeText')
      .mockRejectedValueOnce(new Error('Unavailable'))
    await user.click(copy)
    expect(await screen.findByText(/Select it to copy manually/)).toBeVisible()
    blocked.mockRestore()

    current = { program_type: 'STAMPS', points: '9' }
    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
    expect(await screen.findByText('Stamp balance: 9')).toBeVisible()
    expect(screen.getByText(code)).toBeVisible()

    current = undefined
    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
    await waitFor(() => expect(screen.queryByText(code)).not.toBeInTheDocument())
    expect(screen.queryByRole('img', { name: 'Loyalty card QR code' })).not.toBeInTheDocument()
  } finally {
    focusManager.setFocused(undefined)
  }
})
