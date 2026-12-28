import { act, render, renderHook, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { createMemoryRouter } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { expect, test, vi } from 'vitest'
import { RouteError } from '@/app/fallbacks'
import { AsyncContent } from '@/components/shared/async-content'
import { LoadingButton } from '@/components/shared/loading-button'
import { useLoadingIndicator } from '@/hooks/use-loading-indicator'
import { createI18n } from '@/i18n'
import { ApiError } from '@/lib/api/errors'

test('loading uses the delay, minimum visible time and extended wait threshold', () => {
  vi.useFakeTimers()
  const { result, rerender } = renderHook((pending) => useLoadingIndicator(pending), {
    initialProps: true,
  })
  act(() => vi.advanceTimersByTime(299))
  expect(result.current.visible).toBe(false)
  rerender(false)
  act(() => vi.advanceTimersByTime(1))
  expect(result.current.visible).toBe(false)
  rerender(true)
  act(() => vi.advanceTimersByTime(300))
  expect(result.current).toEqual({ visible: true, extended: false })
  rerender(false)
  act(() => vi.advanceTimersByTime(299))
  expect(result.current.visible).toBe(true)
  act(() => vi.advanceTimersByTime(1))
  expect(result.current.visible).toBe(false)
  rerender(true)
  act(() => vi.advanceTimersByTime(4999))
  expect(result.current.extended).toBe(false)
  act(() => vi.advanceTimersByTime(1))
  expect(result.current.extended).toBe(true)
  rerender(false)
  expect(result.current.extended).toBe(false)
})

test('blocks the submit immediately and renders four content states without withholding results', () => {
  vi.useFakeTimers()
  const locale = createI18n('en')
  const { rerender } = render(
    <I18nextProvider i18n={locale}>
      <LoadingButton pending>Save</LoadingButton>
      <AsyncContent state="loading" />
    </I18nextProvider>,
  )
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  expect(screen.queryByText('Loading…')).toBeNull()
  act(() => vi.advanceTimersByTime(300))
  expect(screen.getByText('Loading…')).toBeInTheDocument()
  rerender(
    <I18nextProvider i18n={locale}>
      <AsyncContent state="success">Results</AsyncContent>
    </I18nextProvider>,
  )
  expect(screen.getByText('Results')).toBeVisible()
  rerender(
    <I18nextProvider i18n={locale}>
      <AsyncContent state="empty" title="No data" description="Add an item." />
    </I18nextProvider>,
  )
  expect(screen.getByText('No data')).toBeVisible()
  rerender(
    <I18nextProvider i18n={locale}>
      <AsyncContent state="empty" filtered title="No data" description="Add an item." />
    </I18nextProvider>,
  )
  expect(screen.getByText('No matching results')).toBeVisible()

  const retry = vi.fn()
  const error = new ApiError('http', 'api.rateLimit', {
    status: 429,
    retryAt: Date.now() + 2000,
    requestId: '123ffff01234ffff',
  })
  rerender(
    <I18nextProvider i18n={locale}>
      <AsyncContent state="error" title="Unavailable" description="" error={error} retry={retry} />
    </I18nextProvider>,
  )
  expect(screen.getByRole('button', { name: 'Try again in 2 seconds.' })).toBeDisabled()
  expect(screen.queryByText(/123ffff01234ffff|429|request reference/i)).toBeNull()
  act(() => vi.advanceTimersByTime(1000))
  expect(screen.getByRole('button', { name: 'Try again in 1 second.' })).toBeDisabled()
  act(() => vi.advanceTimersByTime(1000))
  screen.getByRole('button', { name: 'Try again' }).click()
  expect(retry).toHaveBeenCalledOnce()
})

test('route error fallback renders translated guidance instead of internal details', async () => {
  const router = createMemoryRouter([
    {
      path: '/',
      loader: () => {
        throw new Error('private diagnostic details')
      },
      Component: () => null,
      ErrorBoundary: RouteError,
      HydrateFallback: () => null,
    },
  ])
  render(
    <I18nextProvider i18n={createI18n('en')}>
      <RouterProvider router={router} />
    </I18nextProvider>,
  )
  expect(await screen.findByRole('heading', { name: 'Something went wrong' })).toBeVisible()
  expect(screen.queryByText(/private diagnostic/)).toBeNull()
})
