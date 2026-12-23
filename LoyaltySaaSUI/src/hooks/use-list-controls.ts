import { useSearchParams } from 'react-router'
import { readPagination } from '@/lib/api/list-state'

export function useListControls<Sort extends string>(
  sorts: readonly Sort[],
  initial: Sort,
  initialDirection: 'asc' | 'desc' = 'desc',
) {
  const [params, setParams] = useSearchParams()
  const pagination = readPagination(params)
  const search = (params.get('search') ?? '').trim().slice(0, 255)
  const sort = sorts.find((key) => key === params.get('sort_by')) ?? initial
  const requestedDirection = params.get('sort_direction')
  const direction =
    requestedDirection === 'asc' || requestedDirection === 'desc'
      ? requestedDirection
      : initialDirection
  const active =
    params.get('is_active') === 'true'
      ? true
      : params.get('is_active') === 'false'
        ? false
        : undefined
  function setCriterion(key: string, value: string, replace = false) {
    setCriteria({ [key]: value }, replace)
  }
  function setCriteria(criteria: Record<string, string>, replace = false) {
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous)
        for (const [key, value] of Object.entries(criteria)) {
          if (value) next.set(key, value)
          else next.delete(key)
          if (key !== 'page') next.delete('page')
        }
        return next
      },
      { replace, preventScrollReset: true },
    )
  }
  function reset() {
    setParams({}, { preventScrollReset: true })
  }
  return {
    search,
    sort,
    direction,
    active,
    pagination,
    params,
    setCriterion,
    setCriteria,
    reset,
    filtered: Boolean(search || active !== undefined),
  }
}
