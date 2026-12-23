import { expect, test } from 'vitest'
import { adjustment, fromCents, usdCents, whatsappLink } from '@/features/subscriptions/format'
import { readDates } from '@/features/subscriptions/list-state'

test('pricing and adjustments keep exact cents and preserve missing original amounts', () => {
  expect(usdCents('9999999999.99')).toBe(999999999999n)
  expect(usdCents(' 0.10 ')).toBe(10n)
  expect(usdCents('1.001')).toBeUndefined()
  expect(usdCents('1e3')).toBeUndefined()
  expect(fromCents(35n)).toBe('0.35')
  expect(adjustment('400.00', '399.99')).toEqual({ decrease: true, amount: '0.01' })
  expect(adjustment('400.00', '400.01')).toEqual({ decrease: false, amount: '0.01' })
  expect(adjustment(null, '400.00')).toBeUndefined()
})

test('WhatsApp drafts use a fixed origin and encode bilingual text and punctuation', () => {
  const message = 'مرحبًا Cedar & Co. · 22/12/2026'
  const link = whatsappLink('+972566080310', message)
  expect(link).toBeDefined()
  const parsed = new URL(link ?? '')
  expect(parsed.origin).toBe('https://wa.me')
  expect(parsed.pathname).toBe('/972566080310')
  expect(parsed.searchParams.get('text')).toBe(message)
  expect(whatsappLink('javascript:alert(1)', message)).toBeUndefined()
  expect(whatsappLink(undefined, message)).toBeUndefined()
})

test('date filters require a complete valid ordered calendar range', () => {
  expect(readDates(new URLSearchParams('date_from=2024-02-29&date_to=2024-03-02'))).toEqual({
    date_from: '2024-02-29',
    date_to: '2024-03-02',
  })
  expect(readDates(new URLSearchParams('date_from=2025-02-29&date_to=2025-03-02'))).toEqual({})
  expect(readDates(new URLSearchParams('date_from=2025-03-03&date_to=2025-03-02'))).toEqual({})
  expect(readDates(new URLSearchParams('date_from=2025-03-03'))).toEqual({})
})
