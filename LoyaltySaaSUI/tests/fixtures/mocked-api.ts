import { expect, test as base, type Page } from '@playwright/test'
import { dashboard } from './dashboard'
import { ownerDashboard } from './merchant-workspace'

export const test = base.extend<{ requireApiMocks: void }>({
  requireApiMocks: [
    async ({ context }, use) => {
      const missing = new Set<string>()
      // Explicit page routes take precedence over this context route.
      await context.route(
        (url) => url.pathname.startsWith('/api/v1/'),
        async (route) => {
          const request = route.request()
          missing.add(`${request.method()} ${new URL(request.url()).pathname}`)
          await route.abort()
        },
      )
      await use()
      expect([...missing], 'Unexpected API requests without a mock').toEqual([])
    },
    { auto: true },
  ],
})

export async function mockDashboard(page: Page) {
  for (const [path, json] of Object.entries(dashboard)) {
    await page.route(
      (url) => url.pathname === `/api/v1${path}`,
      (route) => route.fulfill({ json }),
    )
  }
  await mockOwnerDashboard(page)
  await mockEmployeeDashboard(page)
}

export async function mockOwnerDashboard(page: Page) {
  await page.route(
    (url) => url.pathname === '/api/v1/analytics/merchant/dashboard',
    (route) => route.fulfill({ json: ownerDashboard }),
  )
}

export async function mockEmployeeDashboard(page: Page) {
  await page.route(
    (url) => url.pathname === '/api/v1/analytics/employee/overview',
    (route) =>
      route.fulfill({
        json: {
          registrations: null,
          transactions: null,
          earned_points: null,
          redeemed_points: null,
          visits: null,
          redemptions: null,
          recent: [],
        },
      }),
  )
}
