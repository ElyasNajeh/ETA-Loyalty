import type { UseQueryResult } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { AsyncContent } from '@/components/shared/async-content'
import { DataTable, type DataColumn, type PageResult } from '@/components/shared/data-table'
import { ListSelect, SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import type { ApiError } from '@/lib/api/errors'

import { readDates, type Controls } from './list-state'

export function ListCriteria({
  controls,
  sorts,
}: {
  controls: Controls
  sorts: readonly string[]
}) {
  const { t } = useTranslation()
  return (
    <>
      <SearchInput
        value={controls.search}
        label={t('billing.search')}
        onChange={(value) => controls.setCriterion('search', value, true)}
      />
      <ListSelect
        label={t('manage.sortBy')}
        value={controls.sort}
        options={sorts.map((sort) => [sort, t(`billing.sort.${sort}`)])}
        onChange={(value) => controls.setCriterion('sort_by', value)}
      />
      <ListSelect
        label={t('billing.direction')}
        value={controls.direction}
        options={[
          ['desc', t('billing.desc')],
          ['asc', t('billing.asc')],
        ]}
        onChange={(value) => controls.setCriterion('sort_direction', value)}
      />
    </>
  )
}

export function DateFilter({ controls }: { controls: Controls }) {
  const dates = readDates(controls.params)
  return (
    <DateInputs
      key={`${dates.date_from ?? ''}/${dates.date_to ?? ''}`}
      start={dates.date_from ?? ''}
      end={dates.date_to ?? ''}
      update={(date_from, date_to) => controls.setCriteria({ date_from, date_to })}
    />
  )
}

function DateInputs({
  start,
  end,
  update,
}: {
  start: string
  end: string
  update: (start: string, end: string) => void
}) {
  const { t } = useTranslation()
  const [from, setFrom] = useState(start)
  const [to, setTo] = useState(end)
  function apply(nextFrom: string, nextTo: string) {
    if (nextFrom && nextTo && nextFrom <= nextTo && nextTo < '9999-12-31') update(nextFrom, nextTo)
  }
  return (
    <div className="flex flex-wrap items-end gap-2">
      <label className="grid min-w-0 gap-1 text-sm font-semibold">
        {t('billing.dateFrom')}
        <input
          className="auth-input max-w-full"
          type="date"
          dir="ltr"
          value={from}
          max={to || '9999-12-30'}
          onChange={(event) => {
            const value = event.currentTarget.value
            setFrom(value)
            apply(value, to)
          }}
        />
      </label>
      <label className="grid min-w-0 gap-1 text-sm font-semibold">
        {t('billing.dateTo')}
        <input
          className="auth-input max-w-full"
          type="date"
          dir="ltr"
          value={to}
          min={from || undefined}
          max="9999-12-30"
          onChange={(event) => {
            const value = event.currentTarget.value
            setTo(value)
            apply(from, value)
          }}
        />
      </label>
      {(from || to) && (
        <Button
          variant="ghost"
          onClick={() => {
            setFrom('')
            setTo('')
            update('', '')
          }}
        >
          {t('billing.clearDates')}
        </Button>
      )}
      {from && to && from > to && (
        <p role="status" className="text-sm text-danger">
          {t('billing.validation.dates')}
        </p>
      )}
    </div>
  )
}

export function BillingTable<Row extends { id: string }>({
  query,
  result = query.data,
  columns,
  state,
  label,
  filtered,
  renderCard,
}: {
  query: UseQueryResult<PageResult<Row>, ApiError>
  result?: PageResult<Row>
  columns: DataColumn<Row>[]
  state: Controls
  label: string
  filtered: boolean
  renderCard?: (row: Row) => ReactNode
}) {
  const { t } = useTranslation()
  return (
    <DataTable
      result={result}
      columns={columns}
      pagination={state.pagination}
      onPageChange={(page) => state.setCriterion('page', String(page))}
      onPageSize={(size) => state.setCriterion('page_size', String(size))}
      pending={query.isPending || query.isPlaceholderData}
      error={query.error ?? undefined}
      retry={() => void query.refetch()}
      filtered={filtered}
      emptyTitle={t('billing.noRecords')}
      emptyDescription={t('billing.noRecordsHelp')}
      label={label}
      sortColumn={state.sort}
      sortDirection={state.direction}
      renderCard={renderCard}
    />
  )
}

export function QuerySection<Data>({
  query,
  children,
}: {
  query: UseQueryResult<Data, ApiError>
  children: (data: Data) => ReactNode
}) {
  const { t } = useTranslation()
  if (query.data !== undefined) return children(query.data)
  if (query.error)
    return (
      <AsyncContent
        state="error"
        title={t('feedback.errorTitle')}
        description={t('feedback.errorDescription')}
        error={query.error}
        retry={() => void query.refetch()}
      />
    )
  return <AsyncContent state="loading" />
}

export function Metrics({ values }: { values: readonly (readonly [string, string])[] }) {
  return (
    <dl
      className={`grid grid-cols-2 gap-2 sm:grid-cols-3 ${values.length === 6 ? 'xl:grid-cols-6' : 'xl:grid-cols-4'}`}
    >
      {values.map(([label, value]) => (
        <div key={label} className="account-card min-w-0">
          <dt className="text-sm text-muted-foreground">{label}</dt>
          <dd className="wrap-anywhere text-xl font-bold">
            <bdi>{value}</bdi>
          </dd>
        </div>
      ))}
    </dl>
  )
}
