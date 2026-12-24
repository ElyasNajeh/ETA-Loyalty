import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { FilterBar, ListSelect } from '@/components/shared/list-controls'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { validEntityId } from '@/features/auth/contracts'
import { FormFailure } from '@/features/auth/form-controls'
import { translatedField } from '@/features/merchants/data-format'
import { PageHeader } from '@/features/merchants/presentation'
import { TenantFilters } from '@/features/merchants/tenant-filters'
import { usePreferences } from '@/features/preferences/context'
import { useBillingApi } from '@/features/subscriptions/api'
import { date } from '@/features/subscriptions/format'
import { choice, queryPage, readDates } from '@/features/subscriptions/list-state'
import {
  BillingTable,
  DateFilter,
  ListCriteria,
  Metrics,
  QuerySection,
} from '@/features/subscriptions/list-ui'
import { useListControls } from '@/hooks/use-list-controls'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { formatInteger } from '@/lib/format'
import { useSubmissionLock } from '@/lib/forms'

type WalletRecord = components['schemas']['WalletRecord']
type Job = components['schemas']['JobView']
type Summary = components['schemas']['WalletSummary']
const sorts = ['created_at', 'updated_at'] as const
const providers = ['APPLE', 'GOOGLE'] as const
const states = ['PENDING', 'PROCESSING', 'COMPLETED', 'FAILED'] as const
const evidence = ['REGISTERED', 'REPORTED_SAVED', 'NOT_REPORTED', 'UNKNOWN'] as const
const root = '/admin/wallet'

export function Component() {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const state = useListControls(sorts, 'created_at')
  const api = useBillingApi()
  const client = useQueryClient()
  const lock = useSubmissionLock()
  const keys = [...api.summary, 'wallet']
  const [retrying, setRetrying] = useState<Job>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError>()
  const jobs = state.params.get('view') === 'jobs'
  const provider = choice(state.params, 'provider', providers)
  const status = choice(state.params, 'status', states)
  const observation = choice(state.params, 'observation', evidence)
  const filterId = (key: string) => {
    const value = state.params.get(key) ?? undefined
    return validEntityId(value) ? value : undefined
  }
  const merchant = filterId('merchant_id')
  const branch = filterId('branch_id')
  const record = filterId('record_id')
  const base = {
    ...queryPage(state),
    ...readDates(state.params),
    provider,
    merchant_id: merchant,
    branch_id: branch,
  }
  const summary = useQuery<Summary, ApiError>({
    queryKey: [...keys, 'summary', merchant],
    queryFn: ({ signal }) =>
      api.request(`${root}/summary`, { params: { merchant_id: merchant }, signal }),
  })
  const records = useQuery<PageResult<WalletRecord>, ApiError>({
    queryKey: [...keys, 'records', base, observation],
    enabled: !jobs,
    queryFn: ({ signal }) =>
      api.request(`${root}/records`, { params: { ...base, observation }, signal }),
    placeholderData: keepPreviousData,
  })
  const queue = useQuery<PageResult<Job>, ApiError>({
    queryKey: [...keys, 'jobs', base, status, record],
    enabled: jobs,
    queryFn: ({ signal }) =>
      api.request(`${root}/jobs`, { params: { ...base, status, record_id: record }, signal }),
    placeholderData: keepPreviousData,
  })
  const filtered = Boolean(
    state.search ||
    provider ||
    merchant ||
    branch ||
    record ||
    status ||
    observation ||
    base.date_from,
  )
  const common = <T extends WalletRecord | Job>(): DataColumn<T>[] => [
    {
      id: 'merchant',
      header: t('billing.merchant'),
      cell: ({ row: { original } }) => (
        <bdi>
          {translatedField(
            original.merchant_name,
            original.merchant_name_ar,
            original.merchant_name_en,
            language,
          ) ?? original.merchant_name}
        </bdi>
      ),
    },
    {
      id: 'provider',
      header: t('monitor.provider'),
      cell: ({ row }) => t(`monitor.${row.original.provider}`),
    },
    {
      id: 'created',
      header: t('monitor.created'),
      cell: ({ row }) => date(row.original.created_at, language, true),
    },
    {
      id: 'updated',
      header: t('monitor.updated'),
      cell: ({ row }) => date(row.original.updated_at, language, true),
    },
  ]
  const recordColumns: DataColumn<WalletRecord>[] = [
    ...common<WalletRecord>(),
    {
      id: 'reference',
      header: t('monitor.reference'),
      cell: ({ row }) => <bdi className="font-mono text-xs">{row.original.customer_id}</bdi>,
    },
    {
      id: 'observation',
      header: t('monitor.observation'),
      cell: ({ row }) => (
        <>
          <span>{t(`monitor.${row.original.observation}`)}</span>
          {row.original.provider === 'GOOGLE' && (
            <p className="text-xs text-muted-foreground">
              {t('monitor.classReview')} ·{' '}
              {t(
                row.original.class_review
                  ? `monitor.review.${row.original.class_review}`
                  : 'monitor.UNKNOWN',
              )}
            </p>
          )}
          {row.original.save_link_generated && (
            <p className="text-xs text-muted-foreground">{t('monitor.saveLink')}</p>
          )}
        </>
      ),
    },
    {
      id: 'history',
      header: t('billing.history'),
      cell: ({ row }) => (
        <Button
          variant="outline"
          onClick={() =>
            state.setCriteria({ view: 'jobs', record_id: row.original.id, status: '' })
          }
        >
          {t('monitor.jobHistory')}
        </Button>
      ),
    },
  ]
  const jobColumns: DataColumn<Job>[] = [
    ...common<Job>(),
    { id: 'kind', header: t('monitor.jobs'), cell: ({ row }) => t(`monitor.${row.original.kind}`) },
    {
      id: 'status',
      header: t('monitor.state'),
      cell: ({ row }) => (
        <>
          <strong>{t(`monitor.${row.original.status}`)}</strong>
          <p className="text-xs text-muted-foreground">
            {t('monitor.attempts', { count: row.original.attempts })}
          </p>
          {row.original.error && (
            <p className="text-xs text-danger">
              {t(`monitor.errors.${row.original.error}`, {
                defaultValue: t('monitor.failedUpdate'),
              })}
            </p>
          )}
          {row.original.status === 'PENDING' && (
            <bdi className="text-xs">{date(row.original.next_attempt_at, language, true)}</bdi>
          )}
        </>
      ),
    },
    {
      id: 'retry',
      header: t('manage.actions'),
      cell: ({ row }) =>
        row.original.can_retry && (
          <Button variant="outline" disabled={pending} onClick={() => setRetrying(row.original)}>
            {t('actions.retry')}
          </Button>
        ),
    },
  ]

  function retry() {
    if (!retrying) return
    const id = retrying.id
    setRetrying(undefined)
    void lock(async () => {
      setError(undefined)
      setPending(true)
      try {
        await api.request(`${root}/jobs/${id}/retry`, { method: 'POST' })
        toast.success(t('monitor.retryQueued'))
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind !== 'cancelled') setError(issue)
      } finally {
        setPending(false)
        void client.invalidateQueries({ queryKey: keys })
      }
    })
  }

  return (
    <div className="grid gap-3">
      <PageHeader title={t('workspace.wallet')} />
      <QuerySection query={summary}>
        {(metrics) => (
          <>
            <div className="flex flex-wrap gap-3 text-sm font-semibold">
              <span>
                {t('monitor.APPLE')} ·{' '}
                {t(
                  metrics.apple_ready
                    ? 'monitor.ready'
                    : metrics.apple_enabled
                      ? 'monitor.UNAVAILABLE'
                      : metrics.apple_configured
                        ? 'monitor.configuredDisabled'
                        : 'monitor.disabled',
                )}
              </span>
              <span>
                {t('monitor.GOOGLE')} ·{' '}
                {t(
                  metrics.google_ready
                    ? 'monitor.ready'
                    : metrics.google_enabled
                      ? 'monitor.UNAVAILABLE'
                      : metrics.google_configured
                        ? 'monitor.configuredDisabled'
                        : 'monitor.disabled',
                )}
              </span>
              <span>
                {t('monitor.worker')} · {t(`monitor.${metrics.worker_status}`)}
              </span>
              <span>
                {t('monitor.lastCompleted')} · {date(metrics.last_completed_at, language, true)}
              </span>
            </div>
            <Metrics
              values={(
                [
                  ['appleRecords', metrics.apple_records],
                  ['appleRegistered', metrics.apple_registered],
                  ['googleRecords', metrics.google_records],
                  ['googleLinks', metrics.google_links],
                  ['googleReportedSaved', metrics.google_reported_saved],
                  ['PENDING', metrics.pending],
                  ['COMPLETED', metrics.completed],
                  ['FAILED', metrics.failed],
                ] as const
              ).map(([key, count]) => [t(`monitor.${key}`), formatInteger(count, language)])}
            />
          </>
        )}
      </QuerySection>
      <div className="flex flex-wrap gap-2">
        <Button
          variant={jobs ? 'outline' : 'primary'}
          aria-pressed={!jobs}
          onClick={() => state.setCriteria({ view: '', record_id: '', status: '' })}
        >
          {t('monitor.records')}
        </Button>
        <Button
          variant={jobs ? 'primary' : 'outline'}
          aria-pressed={jobs}
          onClick={() => state.setCriteria({ view: 'jobs', observation: '' })}
        >
          {t('monitor.jobs')}
        </Button>
      </div>
      <section className="account-card min-w-0">
        <FilterBar>
          <ListCriteria controls={state} sorts={sorts} />
          <ListSelect
            label={t('monitor.provider')}
            value={provider ?? ''}
            onChange={(value) => state.setCriterion('provider', value)}
            options={[
              ['', t('billing.all')],
              ...providers.map((value): [string, string] => [value, t(`monitor.${value}`)]),
            ]}
          />
          <details>
            <summary className="cursor-pointer p-2 font-semibold">
              {t('billing.advancedFilters')}
            </summary>
            <div className="flex flex-wrap items-end gap-2 p-2">
              <TenantFilters
                merchant={merchant}
                branch={branch}
                onMerchant={(value) => state.setCriteria({ merchant_id: value, branch_id: '' })}
                onBranch={(value) => state.setCriterion('branch_id', value)}
              />
              <ListSelect
                label={t(jobs ? 'monitor.state' : 'monitor.observation')}
                value={(jobs ? status : observation) ?? ''}
                onChange={(value) => state.setCriterion(jobs ? 'status' : 'observation', value)}
                options={[
                  ['', t('billing.all')],
                  ...(jobs ? states : evidence).map((value): [string, string] => [
                    value,
                    t(`monitor.${value}`),
                  ]),
                ]}
              />
              <DateFilter controls={state} />
            </div>
          </details>
          {filtered && (
            <Button variant="ghost" onClick={state.reset}>
              {t('manage.resetFilters')}
            </Button>
          )}
        </FilterBar>
        <FormFailure error={error} wait={0} />
        {jobs ? (
          <BillingTable
            query={queue}
            state={state}
            filtered={filtered}
            columns={jobColumns}
            label={t('monitor.jobs')}
          />
        ) : (
          <BillingTable
            query={records}
            state={state}
            filtered={filtered}
            columns={recordColumns}
            label={t('monitor.records')}
          />
        )}
      </section>
      <ConfirmDialog
        open={Boolean(retrying)}
        title={t('monitor.retryTitle')}
        description={t('monitor.retryHelp')}
        confirmLabel={t('actions.retry')}
        onCancel={() => setRetrying(undefined)}
        onConfirm={retry}
      />
    </div>
  )
}
