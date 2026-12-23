import type { useListControls } from '@/hooks/use-list-controls'

export const plans = ['ANNUAL', 'SEMI_ANNUAL', 'TRIAL'] as const
export const statuses = ['ACTIVE', 'TRIAL', 'EXPIRED', 'INACTIVE'] as const
export const methods = ['CASH', 'BANK_TRANSFER'] as const
export const operations = ['NEW_SUBSCRIPTION', 'RENEWAL', 'BRANCH_UPGRADE'] as const
export const thresholds = ['1', '3', '7', '14', '30'] as const

export function choice<Value extends string>(
  params: URLSearchParams,
  key: string,
  allowed: readonly Value[],
) {
  return allowed.find((value) => value === params.get(key))
}

export type Controls = ReturnType<typeof useListControls<string>>

export function readDates(params: URLSearchParams) {
  const start = params.get('date_from') ?? ''
  const end = params.get('date_to') ?? ''
  if (
    !/^\d{4}-\d{2}-\d{2}$/.test(start) ||
    !/^\d{4}-\d{2}-\d{2}$/.test(end) ||
    start > end ||
    start.startsWith('0000') ||
    end === '9999-12-31'
  )
    return {}
  const valid = (value: string) => {
    const instant = new Date(`${value}T00:00:00.000Z`)
    return !Number.isNaN(instant.valueOf()) && instant.toISOString().slice(0, 10) === value
  }
  return valid(start) && valid(end) ? { date_from: start, date_to: end } : {}
}

export const queryPage = (state: Controls) => ({
  page: state.pagination.pageIndex + 1,
  page_size: state.pagination.pageSize,
  sort_by: state.sort,
  sort_direction: state.direction,
  search: state.search || undefined,
})
