import { parseISO } from 'date-fns'
import type { Language } from '@/features/preferences/preferences'

const locales = { ar: 'ar-PS', en: 'en-US' } satisfies Record<Language, string>
export const businessTimeZone = 'Asia/Hebron'

export function formatDate(value: string, language: Language, withTime = false) {
  const calendarDate = /^\d{4}-\d{2}-\d{2}$/.test(value)
  const date = parseISO(calendarDate ? `${value}T00:00:00Z` : value)
  return new Intl.DateTimeFormat(locales[language], {
    timeZone: calendarDate ? 'UTC' : businessTimeZone,
    dateStyle: 'medium',
    timeStyle: withTime && !calendarDate ? 'short' : undefined,
  }).format(date)
}

function exactFormat(format: Intl.NumberFormat, value: `${number}` | number | bigint) {
  if (typeof value === 'number' && !Number.isSafeInteger(value))
    throw new RangeError('Use an exact value')
  // formatToParts accepts decimal strings and preserves their precision.
  return format
    .formatToParts(value)
    .map(({ value: part }) => part)
    .join('')
}

export function formatInteger(value: string | number | bigint, language: Language) {
  if (typeof value === 'string' && !/^-?\d+$/.test(value))
    throw new RangeError('Expected an integer')
  return exactFormat(
    new Intl.NumberFormat(locales[language]),
    typeof value === 'string' ? BigInt(value) : value,
  )
}

function isDecimal(value: string): value is `${number}` {
  return /^-?\d+(?:\.\d{1,4})?$/.test(value)
}

export function formatCurrency(
  value: string,
  currency: string,
  language: Language,
  minimumFractionDigits?: number,
) {
  if (!isDecimal(value)) throw new RangeError('Expected a decimal value')
  return exactFormat(
    new Intl.NumberFormat(locales[language], {
      style: 'currency',
      currency,
      minimumFractionDigits,
      maximumFractionDigits: Math.max(2, value.split('.')[1]?.length ?? 0),
    }),
    value,
  )
}

export function businessText(
  values: { ar?: string | null; en?: string | null; legacy?: string | null },
  language: Language,
) {
  const text = values[language]
  if (text != null) return { text, legacy: false }
  return values.ar == null && values.en == null && values.legacy != null
    ? { text: values.legacy, legacy: true }
    : null
}
