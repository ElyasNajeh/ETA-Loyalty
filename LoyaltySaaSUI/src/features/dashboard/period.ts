import type { paths } from '@/lib/api/generated'
import { businessTimeZone } from '@/lib/format'

type Params = NonNullable<
  paths['/api/v1/analytics/admin/dashboard/finance']['get']['parameters']['query']
>
export type Preset = NonNullable<Params['preset']> | 'THIS_YEAR'
export const defaultPreset = 'LAST_30_DAYS'
export const presets = [
  'TODAY',
  'LAST_7_DAYS',
  defaultPreset,
  'LAST_90_DAYS',
  'LAST_6_MONTHS',
  'LAST_12_MONTHS',
  'CUSTOM_RANGE',
] as const satisfies readonly Preset[]

export type ReportPeriod =
  | { preset: Exclude<Preset, 'CUSTOM_RANGE'> }
  | { preset: 'CUSTOM_RANGE'; start_date: string; end_date: string }

export function dateValue(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return NaN
  const date = new Date(`${value}T00:00:00Z`)
  return Number.isFinite(date.getTime()) && date.toISOString().startsWith(value)
    ? date.getTime()
    : NaN
}

export function validDates(start: string, end: string) {
  const days = (dateValue(end) - dateValue(start)) / 86_400_000
  const today = new Intl.DateTimeFormat('sv-SE', {
    timeZone: businessTimeZone,
    dateStyle: 'short',
  }).format(new Date())
  return days >= 0 && days <= 365 && start >= '0002-01-01' && end <= today
}

export function readPeriod(
  search: URLSearchParams,
  options: readonly Preset[] = presets,
): ReportPeriod {
  const selected = options.find((preset) => preset === search.get('preset')) ?? defaultPreset
  if (selected !== 'CUSTOM_RANGE') return { preset: selected }
  const start = search.get('start_date') ?? ''
  const end = search.get('end_date') ?? ''
  return validDates(start, end)
    ? { preset: selected, start_date: start, end_date: end }
    : { preset: defaultPreset }
}
