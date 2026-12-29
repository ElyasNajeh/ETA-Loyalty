import AxeBuilder from '@axe-core/playwright'
import { expect } from '@playwright/test'
import { test } from '../fixtures/mocked-api'
import { problem } from '../fixtures/auth'

test.use({ hasTouch: true })

test('the public stamp program fits a 320px RTL viewport and switches to English', async ({
  page,
}) => {
  for (const path of ['me', 'refresh']) {
    await page.route(`**/api/v1/auth/${path}`, (route) =>
      route.fulfill({ status: 401, json: problem('AUTHENTICATION_REQUIRED') }),
    )
  }
  await page.setViewportSize({ width: 320, height: 760 })
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' })
  await page.route('**/api/v1/public/merchants/cedar-bakery/program?*', (route) =>
    route.fulfill({
      json: {
        name: 'Cedar Bakery',
        name_en: 'Cedar Bakery',
        name_ar: 'مخبز الأرز',
        has_logo: false,
        program_type: 'STAMPS',
        earning_mode: 'QUANTITY_BASED',
        currency: 'ILS',
        purchase_amount_per_rule: '10.00',
        minimum_purchase_amount: '0.00',
        maximum_points_per_transaction: null,
        points_per_rule: 1,
        allow_cross_branch_redemption: true,
        branches: {
          items: [
            {
              name: 'East branch',
              name_ar: 'الفرع الشرقي',
              name_en: 'East branch',
              address: 'Market Street',
              address_ar: 'شارع السوق',
              address_en: 'Market Street',
              working_hours: { mon: [{ opens: '20:00', closes: '01:00' }] },
            },
          ],
          total_pages: 1,
        },
      },
    }),
  )
  await page.route('**/api/v1/public/merchants/cedar-bakery/rewards?*', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            name: 'Bread',
            name_en: 'Bread',
            name_ar: 'خبز',
            points_required: 10,
            program_type: 'STAMPS',
          },
        ],
        total_pages: 1,
      },
    }),
  )
  await page.goto('/rewards/cedar-bakery')
  await expect(page.getByRole('heading', { name: 'مخبز الأرز' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'خبز', exact: true })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  const audit = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
    .analyze()
  expect(audit.violations).toEqual([])
  await page.getByRole('button', { name: /English/ }).click()
  await expect(page.getByRole('heading', { name: 'Cedar Bakery' })).toBeVisible()
  await expect(page.getByText('Stamps required: 10')).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
})

test('the registration date control fits in both directions on touch viewports', async ({
  page,
}) => {
  const code = '1'.repeat(32)
  for (const path of ['me', 'refresh']) {
    await page.route(`**/api/v1/auth/${path}`, (route) =>
      route.fulfill({ status: 401, json: problem('AUTHENTICATION_REQUIRED') }),
    )
  }
  await page.route(`**/api/v1/public/customers/enroll/${code}`, (route) =>
    route.fulfill({
      json: {
        merchant_name: 'Cedar Bakery',
        merchant_name_en: 'Cedar Bakery',
        merchant_name_ar: 'مخبز الأرز',
        branch_name: 'East branch',
        branch_name_en: 'East branch',
        branch_name_ar: 'الفرع الشرقي',
        consent_version: 'promotional-v1',
        program_type: 'POINTS',
        has_merchant_logo: false,
      },
    }),
  )
  await page.setViewportSize({ width: 320, height: 760 })
  await page.goto(`/enroll/${code}`)
  const date = page.getByRole('group', { name: /تاريخ الميلاد|Date of birth/ })
  await expect(date).toHaveAccessibleName(/تاريخ الميلاد.*اختياري/)
  await date.getByRole('textbox', { name: 'اليوم' }).fill('٢٩')
  await date.getByRole('textbox', { name: 'الشهر' }).fill('2')
  await date.getByRole('textbox', { name: 'السنة' }).fill('2000')
  for (const direction of ['rtl', 'ltr']) {
    await expect(page.locator('html')).toHaveAttribute('dir', direction)
    for (const width of [320, 375, 390, 414, 768, 1024, 1440, 1920]) {
      await page.setViewportSize({ width, height: 760 })
      const metrics = await date.evaluate((group) => {
        const field = group.getBoundingClientRect()
        const inputs = Array.from(group.querySelectorAll('input'), (input) =>
          input.getBoundingClientRect(),
        )
        return {
          right: Math.max(...inputs.map((box) => box.right)),
          left: Math.min(...inputs.map((box) => box.left)),
          fieldRight: field.right,
          fieldLeft: field.left,
          viewport: document.documentElement.scrollWidth,
        }
      })
      expect(metrics.viewport).toBeLessThanOrEqual(width)
      expect(metrics.right).toBeLessThanOrEqual(metrics.fieldRight + 0.5)
      expect(metrics.left).toBeGreaterThanOrEqual(metrics.fieldLeft - 0.5)
    }
    if (direction === 'rtl') await page.getByRole('button', { name: /English/ }).click()
  }
  await expect(date).toHaveAccessibleName('Date of birth (optional)')
  await expect(date.getByRole('textbox', { name: 'Day' })).toHaveValue('29')
  await expect(date.getByRole('textbox', { name: 'Month' })).toHaveValue('02')
  await expect(date.getByRole('textbox', { name: 'Year' })).toHaveValue('2000')
})
