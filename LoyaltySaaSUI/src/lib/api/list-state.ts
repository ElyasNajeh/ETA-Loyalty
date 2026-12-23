import type { PaginationState } from '@tanstack/react-table'

export const pageSizes = [10, 20, 50, 100] as const
export const initialPagination: PaginationState = { pageIndex: 0, pageSize: 20 }
export const searchDelay = 350

export function readPagination(search: URLSearchParams, maximum = 100): PaginationState {
  const page = search.get('page') ?? ''
  const size = Number(search.get('page_size'))
  const pageIndex = /^[1-9]\d{0,5}$/.test(page) ? Number(page) - 1 : 0
  const pageSize =
    pageSizes.find((option) => option === size && option <= maximum) ??
    Math.min(initialPagination.pageSize, maximum)
  return { pageIndex, pageSize }
}

export function withListCriteria(
  search: URLSearchParams,
  criteria: Partial<
    Record<'search' | 'sort_by' | 'sort_direction' | 'sort_language' | 'page_size', string>
  >,
) {
  const next = new URLSearchParams(search)
  for (const [key, value] of Object.entries(criteria)) {
    if (value) next.set(key, value)
    else next.delete(key)
  }
  if (next.toString() !== search.toString()) next.delete('page')
  return next
}
