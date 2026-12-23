import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, beforeEach, vi } from 'vitest'

export const server = setupServer()
const media = Object.assign(new EventTarget(), { matches: false })

export function setSystemDark(dark: boolean) {
  media.matches = dark
  media.dispatchEvent(new Event('change'))
}

beforeAll(() => server.listen({ onUnhandledFrame: 'error' }))
beforeEach(() => {
  vi.stubGlobal('matchMedia', () => media)
  vi.stubGlobal('scrollTo', () => {})
  setSystemDark(false)
})
afterEach(() => {
  cleanup()
  localStorage.clear()
  document.documentElement.removeAttribute('style')
  delete document.documentElement.dataset.theme
  vi.useRealTimers()
  vi.unstubAllGlobals()
  server.resetHandlers()
})
afterAll(() => server.close())
