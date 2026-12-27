import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { ListSelect, SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { LoadingButton } from '@/components/shared/loading-button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { FormFailure } from '@/features/auth/form-controls'
import { toast } from 'sonner'
import { BillingTable, DateFilter, Metrics, QuerySection } from '@/features/subscriptions/list-ui'
import { choice, queryPage, readDates } from '@/features/subscriptions/list-state'
import { useListControls } from '@/hooks/use-list-controls'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { useSubmissionLock } from '@/lib/forms'
import { formatDate, formatInteger } from '@/lib/format'
import { branchName, useOwnerApi, type Schema } from './api'

const sorts = ['created_at', 'updated_at'] as const
const observations = ['REGISTERED', 'REPORTED_SAVED', 'NOT_REPORTED', 'UNKNOWN'] as const
const classStates = ['DRAFT', 'UNDER_REVIEW', 'APPROVED', 'REJECTED'] as const
type WalletRecord = Schema['MerchantWalletRecord']

export default function WalletRecords({
  provider,
  branchId,
}: {
  provider: 'APPLE' | 'GOOGLE'
  branchId?: string
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const controls = useListControls(sorts, 'created_at')
  const options = provider === 'APPLE' ? [observations[0], observations[2]] : observations.slice(1)
  const observation = choice(controls.params, provider.toLowerCase() + '_observation', options)
  const scope = { provider, branch_id: branchId }
  const dates = readDates(controls.params)
  const params = { ...scope, ...queryPage(controls), ...dates, observation }
  const summary = useQuery<Schema['MerchantWalletSummary'], ApiError>({
    queryKey: [...api.key, 'wallet', 'summary', scope],
    queryFn: ({ signal }) => api.request('/my/wallet/summary', { signal, params: scope }),
  })
  const records = useQuery<PageResult<WalletRecord>, ApiError>({
    queryKey: [...api.key, 'wallet', 'records', params],
    queryFn: ({ signal }) => api.request('/my/wallet/records', { signal, params }),
    placeholderData: keepPreviousData,
  })
  const count = (value: number) => formatInteger(value, api.language)
  const columns: DataColumn<WalletRecord>[] = [
    {
      accessorKey: 'customer_name',
      header: t('owner.customer'),
      cell: ({ row }) => <bdi>{row.original.customer_name}</bdi>,
    },
    {
      accessorKey: 'branch_name',
      header: t('owner.branch'),
      cell: ({ row }) => <bdi>{branchName(row.original, api.language)}</bdi>,
    },
    {
      accessorKey: 'observation',
      header: t('owner.walletDevice'),
      cell: ({ row }) => (
        <span className="rounded-lg bg-muted px-2 py-1 text-xs font-semibold">
          {t(`owner.walletObservation.${row.original.observation}`)}
        </span>
      ),
    },
    ...(provider === 'GOOGLE'
      ? [
          {
            accessorKey: 'class_review',
            header: t('owner.walletClass'),
            cell: ({ row }) => {
              const state = classStates.find((value) => value === row.original.class_review)
              return state ? t(`owner.walletReview.${state}`) : t('owner.walletNoStatus')
            },
          } satisfies DataColumn<WalletRecord>,
        ]
      : []),
    {
      accessorKey: 'created_at',
      header: t('owner.walletCreated'),
      cell: ({ row }) => formatDate(row.original.created_at, api.language),
    },
    {
      accessorKey: 'update_status',
      header: t('owner.walletJob'),
      cell: ({ row }) => {
        const { update_status: status, update_at: updated } = row.original
        return (
          <div className="grid gap-1">
            <span>{status ? t(`owner.walletJobState.${status}`) : t('owner.walletNoStatus')}</span>
            {updated && (
              <time className="text-xs text-muted-foreground" dateTime={updated}>
                {formatDate(updated, api.language, true)}
              </time>
            )}
          </div>
        )
      },
    },
    {
      id: 'open',
      header: t('owner.actions'),
      cell: ({ row }) => (
        <Button variant="outline" asChild>
          <Link
            to={{
              pathname: `/merchant/customers/${row.original.customer_id}`,
              search: new URLSearchParams({ branch: row.original.branch_id }).toString(),
            }}
          >
            {t('owner.details')}
          </Link>
        </Button>
      ),
    },
  ]
  return (
    <>
      <section className="workspace-panel grid gap-3">
        <QuerySection query={summary}>
          {(data) => (
            <>
              <p className="font-semibold">
                {t(data.available ? 'owner.walletAvailable' : 'owner.walletUnavailable')}
              </p>
              <Metrics
                values={[
                  [
                    t(provider === 'APPLE' ? 'owner.walletPasses' : 'owner.walletObjects'),
                    count(data.records),
                  ],
                  [
                    t(provider === 'APPLE' ? 'owner.walletRegistered' : 'owner.walletReported'),
                    count(data.device_reports),
                  ],
                  [t('owner.walletPending'), count(data.pending)],
                  [t('owner.walletProcessed'), count(data.completed)],
                  [t('owner.walletFailed'), count(data.failed)],
                  ...(provider === 'GOOGLE'
                    ? [[t('owner.walletSaveLinks'), count(data.google_save_links ?? 0)] as const]
                    : []),
                  ...(provider === 'GOOGLE'
                    ? [
                        [
                          t('owner.walletApprovedClasses'),
                          `${count(data.approved_classes ?? 0)} / ${count(data.classes ?? 0)}`,
                        ] as const,
                      ]
                    : []),
                ]}
              />
              {provider === 'GOOGLE' && (
                <p className="text-sm text-muted-foreground">{t('owner.walletIssuanceRule')}</p>
              )}
              <p className="text-sm text-muted-foreground">{t('owner.walletObservationHelp')}</p>
            </>
          )}
        </QuerySection>
      </section>
      <section className="workspace-panel grid min-w-0 gap-3">
        <div className="flex flex-wrap items-end gap-3">
          <SearchInput
            label={t('owner.walletSearch')}
            value={controls.search}
            onChange={(value) => controls.setCriterion('search', value, true)}
          />
          <ListSelect
            label={t('owner.walletDevice')}
            value={observation ?? ''}
            options={[
              ['', t('owner.allStatuses')],
              ...options.map((value): [string, string] => [
                value,
                t(`owner.walletObservation.${value}`),
              ]),
            ]}
            onChange={(value) =>
              controls.setCriterion(provider.toLowerCase() + '_observation', value)
            }
          />
          <ListSelect
            label={t('manage.sortBy')}
            value={controls.sort}
            options={sorts.map((sort) => [sort, t(`owner.walletSort.${sort}`)])}
            onChange={(value) => controls.setCriterion('sort_by', value)}
          />
          <ListSelect
            label={t('billing.direction')}
            value={controls.direction}
            options={[
              ['asc', t('billing.asc')],
              ['desc', t('billing.desc')],
            ]}
            onChange={(value) => controls.setCriterion('sort_direction', value)}
          />
          <DateFilter controls={controls} />
        </div>
        <BillingTable
          query={records}
          columns={columns}
          state={controls}
          label={t(provider === 'APPLE' ? 'owner.cardTab.apple' : 'owner.cardTab.google')}
          filtered={Boolean(controls.search || observation || dates.date_from)}
        />
      </section>
      {provider === 'GOOGLE' && <GoogleUpdates branchId={branchId} />}
    </>
  )
}

const googleStatuses = ['FAILED', 'PENDING', 'PROCESSING', 'COMPLETED'] as const
type GoogleJob = Schema['MerchantGoogleJob']

function GoogleUpdates({ branchId }: { branchId?: string }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const [expanded, setExpanded] = useState(false)
  const [confirmation, setConfirmation] = useState<GoogleJob>()
  const [pending, setPending] = useState<string>()
  const [failure, setFailure] = useState<ApiError>()
  const lock = useSubmissionLock()
  const [page, setPage] = useState(1)
  const [status, setStatus] = useState<(typeof googleStatuses)[number] | undefined>('FAILED')
  const params = { branch_id: branchId, status, page, page_size: 20 }
  const query = useQuery<PageResult<GoogleJob>, ApiError>({
    queryKey: [...api.key, 'wallet', 'google-jobs', params],
    queryFn: ({ signal }) => api.request('/my/wallet/google/jobs', { signal, params }),
    enabled: expanded,
    placeholderData: keepPreviousData,
  })
  return (
    <section className="workspace-panel grid min-w-0 gap-3">
      <Button
        variant="outline"
        onClick={() => setExpanded(!expanded)}
        aria-expanded={expanded}
        className="justify-self-start"
      >
        {t('owner.walletUpdateHistory')}
      </Button>
      {expanded && (
        <>
          <ListSelect
            label={t('owner.walletJob')}
            value={status ?? ''}
            options={[
              ['', t('owner.allStatuses')],
              ...googleStatuses.map((value): [string, string] => [
                value,
                t(`owner.walletJobState.${value}`),
              ]),
            ]}
            onChange={(value) => {
              setStatus(googleStatuses.find((status) => status === value))
              setPage(1)
            }}
          />
          <FormFailure error={failure} />
          <QuerySection query={query}>
            {(data) => (
              <>
                {data.items.length ? (
                  <ul className="divide-y divide-border">
                    {data.items.map((job) => (
                      <li
                        key={job.id}
                        className="flex flex-wrap items-center justify-between gap-2 py-3"
                      >
                        <div className="grid gap-1">
                          <strong>{t(`owner.walletJobKind.${job.kind}`)}</strong>
                          <span className="text-sm">
                            <bdi>
                              {job.branch_name
                                ? branchName({ ...job, branch_name: job.branch_name }, api.language)
                                : t('owner.rewardMerchantScope')}
                            </bdi>
                            {' · '}
                            {t(`owner.walletJobState.${job.status}`)}
                            {' · '}
                            {formatDate(job.updated_at, api.language, true)}
                          </span>
                        </div>
                        {job.can_retry && job.branch_id && (
                          <LoadingButton
                            variant="outline"
                            pending={pending === job.id}
                            disabled={Boolean(pending) || query.isPlaceholderData}
                            onClick={() => setConfirmation(job)}
                          >
                            {t('owner.walletRetry')}
                          </LoadingButton>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-muted-foreground">{t('billing.noRecords')}</p>
                )}
                {data.total_pages > 1 && (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      disabled={page <= 1}
                      onClick={() => setPage(page - 1)}
                    >
                      {t('owner.previous')}
                    </Button>
                    <Button
                      variant="outline"
                      disabled={page >= data.total_pages}
                      onClick={() => setPage(page + 1)}
                    >
                      {t('owner.next')}
                    </Button>
                  </div>
                )}
              </>
            )}
          </QuerySection>
        </>
      )}
      {confirmation && (
        <ConfirmDialog
          open
          title={t('owner.walletRetry')}
          description={t('owner.walletRetryConfirm')}
          confirmLabel={t('owner.walletRetry')}
          onCancel={() => setConfirmation(undefined)}
          onConfirm={() => {
            const job = confirmation
            setConfirmation(undefined)
            void lock(async () => {
              setPending(job.id)
              setFailure(undefined)
              try {
                await api.request(`/my/wallet/google/jobs/${job.id}/retry`, {
                  method: 'POST',
                  params: { branch_id: job.branch_id ?? undefined },
                })
                toast.success(t('owner.walletRetryQueued'))
              } catch (cause) {
                const error = normalizeApiError(cause)
                if (error.kind !== 'cancelled') setFailure(error)
              } finally {
                void cache.invalidateQueries({ queryKey: [...api.key, 'wallet'] })
                setPending(undefined)
              }
            })
          }}
        />
      )}
    </section>
  )
}
