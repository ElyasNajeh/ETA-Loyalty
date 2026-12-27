import {
  columnFilteringFeature,
  rowPaginationFeature,
  rowSortingFeature,
  tableFeatures,
  useTable,
  type ColumnDef,
  type PaginationState,
} from '@tanstack/react-table'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { AsyncContent } from './async-content'
import { pageSizes } from '@/lib/api/list-state'
import { type ApiError } from '@/lib/api/errors'
import { useDesktopLayout } from '@/hooks/use-desktop-layout'

const features = tableFeatures({ rowPaginationFeature, rowSortingFeature, columnFilteringFeature })
const emptyRows: never[] = []
export type DataColumn<Row extends { id: string }> = ColumnDef<typeof features, Row>

export interface PageResult<Row> {
  items: Row[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export function DataTable<Row extends { id: string }>({
  result,
  columns,
  pagination,
  onPageChange,
  onPageSize,
  pending,
  error,
  retry,
  filtered,
  emptyTitle,
  emptyDescription,
  label,
  sortColumn,
  sortDirection,
  renderCard,
}: {
  result?: PageResult<Row>
  columns: DataColumn<Row>[]
  pagination: PaginationState
  onPageChange: (page: number) => void
  onPageSize: (size: number) => void
  pending: boolean
  error?: ApiError
  retry: () => void
  filtered: boolean
  emptyTitle: string
  emptyDescription: string
  label: string
  sortColumn: string
  sortDirection: 'asc' | 'desc'
  renderCard?: (row: Row) => ReactNode
}) {
  const { t } = useTranslation()
  const desktop = useDesktopLayout()
  const table = useTable({
    features,
    data: result?.items ?? emptyRows,
    columns,
    getRowId: (row) => row.id,
    manualPagination: true,
    manualSorting: true,
    manualFiltering: true,
    state: { pagination },
    rowCount: result?.total ?? 0,
  })
  if (error && !result)
    return (
      <AsyncContent
        state="error"
        title={t('feedback.errorTitle')}
        description={t('feedback.errorDescription')}
        error={error}
        retry={retry}
      />
    )
  if (pending && !result) return <AsyncContent state="loading" />
  if (!result) return null
  const rows = table.getRowModel().rows
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3">
      {error && (
        <AsyncContent
          state="error"
          title={t('feedback.errorTitle')}
          description={t('feedback.errorDescription')}
          error={error}
          retry={retry}
        />
      )}
      <AsyncContent state="success" refreshing={pending}>
        {rows.length === 0 ? (
          <AsyncContent
            state="empty"
            title={emptyTitle}
            description={emptyDescription}
            filtered={filtered}
          />
        ) : desktop && !renderCard ? (
          <div
            className="overflow-x-auto rounded-md focus-visible:outline-offset-[-2px]"
            tabIndex={0}
            role="region"
            aria-label={label}
          >
            <table className="w-full text-sm" aria-label={label}>
              <thead className="border-b border-border bg-muted/55">
                {table.getHeaderGroups().map((group) => (
                  <tr key={group.id}>
                    {group.headers.map((header) => (
                      <th
                        className="px-3 py-2.5 text-start font-semibold whitespace-nowrap"
                        scope="col"
                        key={header.id}
                        aria-sort={
                          header.column.id === sortColumn
                            ? sortDirection === 'asc'
                              ? 'ascending'
                              : 'descending'
                            : undefined
                        }
                      >
                        <table.FlexRender header={header} />
                      </th>
                    ))}
                  </tr>
                ))}
              </thead>
              <tbody className="divide-y divide-border">
                {rows.map((row) => (
                  <tr className="transition-colors hover:bg-muted/40" key={row.id}>
                    {row.getAllCells().map((cell) => (
                      <td
                        className="px-3 py-2 align-middle [&_[data-slot=button]]:whitespace-nowrap"
                        key={cell.id}
                      >
                        <table.FlexRender cell={cell} />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <ul className="grid gap-3 md:grid-cols-2" aria-label={label}>
            {rows.map((row) => (
              <li key={row.id} className="min-w-0 rounded-xl border border-border p-3.5">
                {renderCard ? (
                  renderCard(row.original)
                ) : (
                  <dl className="grid gap-2.5">
                    {row.getAllCells().map((cell) => (
                      <div key={cell.id} className="min-w-0">
                        <dt className="text-xs font-semibold text-muted-foreground">
                          {typeof cell.column.columnDef.header === 'string'
                            ? cell.column.columnDef.header
                            : ''}
                        </dt>
                        <dd className="wrap-anywhere text-sm">
                          <table.FlexRender cell={cell} />
                        </dd>
                      </div>
                    ))}
                  </dl>
                )}
              </li>
            ))}
          </ul>
        )}
      </AsyncContent>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3 text-sm">
        <label className="flex items-center gap-2">
          {t('manage.pageSize')}
          <select
            className="min-h-11 rounded-lg border border-border-strong bg-surface px-2"
            value={pagination.pageSize}
            onChange={(event) => onPageSize(Number(event.currentTarget.value))}
          >
            {pageSizes.map((size) => (
              <option key={size} value={size}>
                {t('manage.number', { count: size })}
              </option>
            ))}
          </select>
        </label>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="px-1" aria-live="polite">
            {t('manage.pageSummary', {
              page: result.page,
              pages: Math.max(1, result.total_pages),
              total: result.total,
            })}
          </span>
          <Button
            variant="outline"
            className="w-11 px-0"
            aria-label={t('manage.previousPage')}
            disabled={pending || result.page <= 1}
            onClick={() => onPageChange(result.page - 1)}
          >
            <ChevronLeft size={18} className="rtl:rotate-180" aria-hidden="true" />
          </Button>
          <Button
            variant="outline"
            className="w-11 px-0"
            aria-label={t('manage.nextPage')}
            disabled={pending || result.page >= result.total_pages}
            onClick={() => onPageChange(result.page + 1)}
          >
            <ChevronRight size={18} className="rtl:rotate-180" aria-hidden="true" />
          </Button>
        </div>
      </div>
    </div>
  )
}
