import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { beforeAll, expect, test } from 'vitest'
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
    expect(window.location.hash).toBe('')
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

test('enrollment retains the customer draft after invalid input and keeps the card usable if Google returns an unsafe target', async () => {
  const code = 'a'.repeat(32)
  const enrollment = `${base}/customers/enroll/${code}`
  const attempts: unknown[] = []
  let saves = 0
  writePreferences({ ...defaults, language: 'en' })
  server.use(
    http.get(enrollment, () =>
      HttpResponse.json({ merchant_name: 'Cedar Market', merchant_slug: 'cedar-market' }),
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
  await user.type(phone, '123')
  await user.click(join)
  await screen.findByText('Check the value entered in this field.')
  expect(name).toHaveValue('Fixture Customer')
  expect(phone).toHaveValue('123')
  await user.clear(phone)
  await user.type(phone, '+970590000000')
  await user.click(join)
  await user.click(await screen.findByRole('button', { name: 'Continue to your card' }))
  const google = await screen.findByRole('button', { name: 'Add to Google Wallet' })
  await user.click(google)
  expect(await screen.findByRole('alert')).toHaveTextContent('Your card could not be opened')
  expect(google).toBeEnabled()
  expect(screen.getByText('Points balance: 25')).toBeVisible()
  expect(router.state.location.pathname).toBe(path)
  expect(saves).toBe(1)
  expect(attempts).toEqual([
    { full_name: 'Fixture Customer', phone: '123' },
    { full_name: 'Fixture Customer', phone: '+970590000000' },
  ])
}, 20_000)
