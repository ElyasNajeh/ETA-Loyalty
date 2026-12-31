import { expect, test } from 'vitest'
import { normalizeCustomerPhone } from '@/lib/customer-phone'

test.each([
  ['0599 123 456', 'PS', '+970599123456'],
  ['0599 123 456', 'IL', '+972599123456'],
  ['٠٥٩٩-١٢٣-٤٥٦', 'IL', '+972599123456'],
  ['00972 599 123 456', 'PS', '+972599123456'],
  ['+970 599 123 456', 'IL', '+970599123456'],
  ['٠٥٠ ٢٣٤ ٥٦٧٨', 'PS', undefined],
  ['٠٥٠ ٢٣٤ ٥٦٧٨', 'IL', '+972502345678'],
  ['+9720701234567', 'IL', undefined],
  ['+9720502345678', 'PS', undefined],
  ['972502345678', 'IL', undefined],
  ['+1 (202) 555-0143', 'PS', '+12025550143'],
  ['+970 599 ext 123456', 'PS', undefined],
  ['00972\n502345678', 'PS', undefined],
] as const)('normalizes %s against the selected %s numbering plan', (input, country, expected) => {
  expect(normalizeCustomerPhone(input, country)).toBe(expected)
})
