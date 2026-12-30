import { VoucherConversion } from '@/components/shared/voucher-value'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { AsyncContent } from '@/components/shared/async-content'
import type { DataColumn, PageResult } from '@/components/shared/data-table'
import { ListSelect, SearchInput } from '@/components/shared/list-controls'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { useIdentity } from '@/features/auth/context'
import { staffCan } from './staff-access'
import { FormFailure } from '@/features/auth/form-controls'
import { BillingTable, Metrics, QuerySection } from '@/features/subscriptions/list-ui'
import { choice, queryPage } from '@/features/subscriptions/list-state'
import { useListControls } from '@/hooks/use-list-controls'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { businessText, formatInteger } from '@/lib/format'
import { useSubmissionLock } from '@/lib/forms'
import {
  branchOperational,
  hasCoverage,
  useBranchSubscription,
  useOwnerApi,
  useOwnerBranch,
  useOwnerEntitlement,
  type Schema,
} from './api'
import { InvalidBranch } from './presentation'
import { loyaltyActionLabel } from './loyalty-input'
import { RewardCard } from './reward-catalog'
import { rewardImage, rewardName, rewardTypes } from './reward-model'

const Operations = lazy(() => import('./operations'))
const sorts = ['created_at', 'name', 'points_required'] as const
type Reward = Schema['RewardResponse']

export function Component() {
  const branch = useOwnerBranch()
  if (branch.invalid) return <InvalidBranch />
  return <Rewards key={branch.branchId ?? 'all'} />
}

function Rewards() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const cache = useQueryClient()
  const entitlement = useOwnerEntitlement()
  const coverage = useBranchSubscription(branch.branchId)
  const editable = hasCoverage(entitlement.data?.status)
  const canRedeem = staffCan(useIdentity(), 'redeem')
  const redeemable =
    canRedeem &&
    Boolean(api.employee ? branch.branchId : coverage.data && branchOperational(coverage.data))
  const [, setParams] = useSearchParams()
  const state = useListControls(sorts, 'created_at')
  const cards = state.params.get('view') === 'cards'
  const kind = choice(state.params, 'type', rewardTypes)
  const params = {
    ...queryPage(state),
    sort_by: state.sort,
    sort_language: api.language,
    is_active: state.active,
    reward_type: kind,
  }
  const query = useQuery<PageResult<Reward>, ApiError>({
    queryKey: [...api.key, 'rewards', 'catalog', params],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => api.request('/my/rewards', { signal, params }),
  })
  const statistics = useQuery<Schema['LoyaltyReport'], ApiError>({
    queryKey: [...api.key, 'analytics', 'reward-summary', branch.branchId],
    enabled: !api.employee,
    queryFn: ({ signal }) =>
      api.request('/analytics/merchant/loyalty', {
        signal,
        params: {
          preset: 'LAST_30_DAYS',
          branch_id: branch.branchId,
          page_size: 1,
          include_reward_counts: true,
        },
      }),
  })
  const [pending, setPending] = useState(false)
  const [confirmation, setConfirmation] = useState<{ row: Reward; previous?: Reward }>()
  const [reward, setReward] = useState<string>()
  const [error, setError] = useState<ApiError>()
  const lock = useSubmissionLock()
  const link = (path: string) => ({ pathname: path, search: state.params.toString() })
  const count = (value?: number | string | null) =>
    value == null ? '—' : formatInteger(value, api.language)
  const status = (row: Reward) => (
    <span className="rounded-md bg-muted px-2 py-1 text-xs font-semibold">
      {t(row.is_active ? 'owner.enabled' : 'owner.disabled')}
    </span>
  )
  function actions(row: Reward) {
    return (
      <div className="flex flex-wrap gap-2">
        {!api.employee && (
          <Button asChild variant="outline">
            <Link to={link(`/merchant/rewards/${row.id}`)}>
              {t(editable ? 'owner.rewardEdit' : 'owner.details')}
            </Link>
          </Button>
        )}
        {editable && (
          <Button variant="ghost" disabled={pending} onClick={() => setConfirmation({ row })}>
            {t(row.is_active ? 'owner.rewardDeactivate' : 'owner.rewardActivate')}
          </Button>
        )}
        {row.is_active && canRedeem && (
          <Button variant="ghost" disabled={!redeemable} onClick={() => setReward(row.id)}>
            {t(loyaltyActionLabel('redeem', row.program_type ?? api.programType))}
          </Button>
        )}
      </div>
    )
  }
  const columns: DataColumn<Reward>[] = [
    {
      accessorKey: 'name',
      header: t('owner.rewardName'),
      cell: ({ row }) => (
        <>
          <bdi>{rewardName(row.original, api.language)}</bdi>
          <p className="text-xs text-muted-foreground wrap-anywhere" dir="auto">
            {
              businessText(
                {
                  ar: row.original.description_ar,
                  en: row.original.description_en,
                  legacy: row.original.description,
                },
                api.language,
              )?.text
            }
          </p>
        </>
      ),
    },
    {
      accessorKey: 'points_required',
      header: t(api.programType === 'STAMPS' ? 'owner.rewardStampCost' : 'owner.rewardCost'),
      cell: ({ row }) =>
        row.original.reward_type === 'VOUCHER' && row.original.program_type !== 'STAMPS' ? (
          <VoucherConversion
            points={row.original.points_required}
            value={row.original.reward_value}
            currency={row.original.currency}
            language={api.language}
          />
        ) : row.original.program_type === 'STAMPS' ? (
          t('owner.stampsValue', { points: count(row.original.points_required) })
        ) : (
          count(row.original.points_required)
        ),
    },
    {
      accessorKey: 'reward_type',
      header: t('owner.rewardType'),
      cell: ({ row }) => t(`owner.rewardTypes.${row.original.reward_type}`),
    },
    { id: 'scope', header: t('owner.branch'), cell: () => t('owner.rewardMerchantScope') },
    {
      accessorKey: 'is_active',
      header: t('owner.rewardStatus'),
      cell: ({ row }) => status(row.original),
    },
    { id: 'actions', header: t('owner.actions'), cell: ({ row }) => actions(row.original) },
  ]
  return (
    <div className="grid min-w-0 gap-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">{t('workspace.ownerRewards')}</h1>
        {editable && (
          <Button asChild>
            <Link to={link('/merchant/rewards/new')}>{t('owner.rewardCreate')}</Link>
          </Button>
        )}
      </header>
      {!api.employee && (
        <QuerySection query={statistics}>
          {(data) => (
            <Metrics
              values={[
                [t('owner.rewardTotal'), count(data.reward_count)],
                [t('owner.rewardActive'), count(data.active_reward_count)],
                [t('owner.rewardRedemptions'), count(data.activity.redemptions.current)],
                [
                  t(
                    data.activity.program_type === 'STAMPS'
                      ? 'owner.redeemedStamps'
                      : 'owner.redeemed',
                  ),
                  count(data.activity.redeemed_points.current),
                ],
              ]}
            />
          )}
        </QuerySection>
      )}
      {!api.employee && (
        <p className="text-sm text-muted-foreground">{t('owner.rewardSummaryScope')}</p>
      )}
      {canRedeem && !redeemable && (
        <p className="text-sm text-muted-foreground">
          {t(
            branch.branchId ? 'owner.branchOperationsUnavailable' : 'owner.chooseBranchForActions',
          )}
        </p>
      )}
      <FormFailure error={error} />
      <section className="workspace-panel grid min-w-0 gap-3">
        <div className="flex flex-wrap items-end gap-3">
          <SearchInput
            label={t('owner.rewardSearch')}
            value={state.search}
            onChange={(value) => state.setCriterion('search', value, true)}
          />
          <ListSelect
            label={t('owner.rewardType')}
            value={kind ?? ''}
            options={[
              ['', t('owner.allTypes')],
              ...rewardTypes.map((value): [string, string] => [
                value,
                t(`owner.rewardTypes.${value}`),
              ]),
            ]}
            onChange={(value) => state.setCriterion('type', value)}
          />
          <ListSelect
            label={t('owner.rewardStatus')}
            value={state.active === undefined ? '' : String(state.active)}
            options={[
              ['', t('owner.allStatuses')],
              ['true', t('owner.enabled')],
              ['false', t('owner.disabled')],
            ]}
            onChange={(value) => state.setCriterion('is_active', value)}
          />
          <ListSelect
            label={t('manage.sortBy')}
            value={state.sort}
            options={sorts.map((value) => [
              value,
              t(
                value === 'points_required' && api.programType === 'STAMPS'
                  ? 'owner.rewardStampCost'
                  : `owner.rewardSort.${value}`,
              ),
            ])}
            onChange={(value) => state.setCriterion('sort_by', value)}
          />
          <ListSelect
            label={t('billing.direction')}
            value={state.direction}
            options={[
              ['asc', t('billing.asc')],
              ['desc', t('billing.desc')],
            ]}
            onChange={(value) => state.setCriterion('sort_direction', value)}
          />
          <div className="flex gap-1">
            {[false, true].map((value) => (
              <Button
                key={String(value)}
                variant="outline"
                aria-pressed={cards === value}
                onClick={() => {
                  const next = new URLSearchParams(state.params)
                  if (value) next.set('view', 'cards')
                  else next.delete('view')
                  setParams(next, { preventScrollReset: true })
                }}
              >
                {t(value ? 'owner.rewardCards' : 'owner.rewardTable')}
              </Button>
            ))}
          </div>
        </div>
        <BillingTable
          query={query}
          columns={columns}
          state={state}
          label={t('workspace.ownerRewards')}
          filtered={state.filtered || Boolean(kind)}
          renderCard={
            cards
              ? (row) => (
                  <RewardCard
                    name={rewardName(row, api.language)}
                    description={
                      businessText(
                        { ar: row.description_ar, en: row.description_en, legacy: row.description },
                        api.language,
                      )?.text
                    }
                    points={row.points_required}
                    voucher={
                      row.reward_type === 'VOUCHER' && row.program_type !== 'STAMPS'
                        ? { value: row.reward_value, currency: row.currency }
                        : undefined
                    }
                    unit={row.program_type}
                    image={rewardImage(row)}
                    status={status(row)}
                    language={api.language}
                    actions={
                      <>
                        <p className="text-xs text-muted-foreground">
                          {t('owner.rewardMerchantScope')}
                        </p>
                        {actions(row)}
                      </>
                    }
                  />
                )
              : undefined
          }
        />
      </section>
      {confirmation && (
        <ConfirmDialog
          open
          title={t(
            confirmation.previous
              ? 'owner.replaceReward'
              : confirmation.row.is_active
                ? 'owner.rewardDeactivate'
                : 'owner.rewardActivate',
          )}
          description={
            confirmation.previous
              ? t('owner.replaceRewardHelp', {
                  name: rewardName(confirmation.previous, api.language),
                })
              : t('owner.rewardToggleHelp')
          }
          confirmLabel={t('owner.saveLoyalty')}
          onCancel={() => setConfirmation(undefined)}
          onConfirm={() => {
            const { row, previous } = confirmation
            setConfirmation(undefined)
            void lock(async () => {
              setPending(true)
              setError(undefined)
              try {
                await api.request(`/my/rewards/${row.id}`, {
                  method: 'PATCH',
                  data: { is_active: !row.is_active, replace_active_reward_id: previous?.id },
                })
                void cache.invalidateQueries({ queryKey: [...api.key, 'rewards'] })
                void cache.invalidateQueries({ queryKey: [...api.key, 'analytics'] })
                void cache.invalidateQueries({ queryKey: [...api.key, 'reward-preview'] })
                void cache.invalidateQueries({ queryKey: [...api.key, 'customers'] })
                toast.success(t('owner.rewardSaved'))
              } catch (cause) {
                const issue = normalizeApiError(cause)
                if (issue.info.code === 'ACTIVE_REWARD_CONFLICT') {
                  try {
                    const active = await api.request<Reward | null>('/my/rewards/active')
                    const current = active?.id !== row.id ? active : undefined
                    if (current) {
                      setConfirmation({ row, previous: current })
                      return
                    }
                  } catch (fetchError) {
                    setError(normalizeApiError(fetchError))
                    return
                  }
                }
                if (issue.kind !== 'cancelled') setError(issue)
              } finally {
                setPending(false)
              }
            })
          }}
        />
      )}
      {reward && branch.branchId && redeemable && (
        <Suspense fallback={<AsyncContent state="loading" />}>
          <Operations
            action="redeem"
            rewardId={reward}
            branchId={branch.branchId}
            close={() => setReward(undefined)}
          />
        </Suspense>
      )}
    </div>
  )
}
