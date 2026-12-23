import { expect, test } from 'vitest'
import { businessText, formatCurrency, formatDate, formatInteger } from '@/lib/format'

test('large points and merchant currency remain exact', () => {
  expect(formatInteger('9223372036854775807', 'en')).toBe('9,223,372,036,854,775,807')
  expect(formatCurrency('99999999999999.9999', 'USD', 'en')).toBe('$99,999,999,999,999.9999')
  expect(formatCurrency('12.125', 'ILS', 'ar')).toMatch(/١٢/)
  expect(() => formatInteger(Number.MAX_SAFE_INTEGER + 1, 'en')).toThrow()
})

test('calendar days and Asia/Hebron timestamp formatting are distinct', () => {
  expect(formatDate('2026-10-24', 'en')).toBe('Oct 24, 2026')
  expect(formatDate('2026-01-01T22:30:00Z', 'en')).toBe('Jan 2, 2026')
})

test('shows the selected language or a labeled legacy value only when the pair is absent', () => {
  expect(businessText({ ar: 'الفرع', en: 'Branch', legacy: 'Branch' }, 'ar')).toEqual({
    text: 'الفرع',
    legacy: false,
  })
  expect(businessText({ ar: null, en: null, legacy: 'Saved value' }, 'ar')).toEqual({
    text: 'Saved value',
    legacy: true,
  })
  expect(businessText({ ar: 'الفرع', legacy: 'Old' }, 'en')).toBeNull()
})
