import { useQuery } from '@tanstack/react-query'
import { useLocation, useOutletContext, useSearchParams } from 'react-router'
import { useIdentity, useSession } from '@/features/auth/context'
import { validEntityId } from '@/features/auth/contracts'
import type { ReportPeriod } from '@/features/dashboard/period'
import { usePreferences } from '@/features/preferences/context'
import type { PageResult } from '@/components/shared/data-table'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import type { ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { accountQueryKey } from '@/lib/api/query'
import { businessText } from '@/lib/format'

export type Schema = components['schemas']
export type BranchSubscription = Schema['OwnerBranchSubscription']

export function useOwnerApi() {
  const { id, merchant_id, branch_id, role, permissions } = useIdentity()
  const { request } = useSession()
  const programType = useOutletContext<WorkspaceBranding>()?.programType
  const {
    preferences: { language },
  } = usePreferences()
  const key = [
    ...accountQueryKey({ userId: id, merchantId: merchant_id, branchId: branch_id }),
    'owner',
    ...(role === 'EMPLOYEE' ? [permissions] : []),
  ] as const
  return {
    request,
    key,
    language,
    programType,
    employee: role === 'EMPLOYEE',
    merchantId: merchant_id ?? '',
  }
}

export function useOwnerBranch() {
  const [params, setParams] = useSearchParams()
  const { state } = useLocation()
  const requested = params.get('branch') ?? ''
  const identity = useIdentity()
  const employee = identity.role === 'EMPLOYEE'
  const requestedId = validEntityId(requested) ? requested.toLowerCase() : undefined
  const invalid =
    Boolean(requested) && (!requestedId || (employee && requestedId !== identity.branch_id))
  const branchId = invalid ? undefined : employee ? (identity.branch_id ?? undefined) : requestedId
  const selected = employee ? '' : (branchId ?? requested)
  return {
    selected,
    branchId,
    invalid,
    select(branch: string) {
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous)
          if (branch) next.set('branch', branch)
          else next.delete('branch')
          next.delete('page')
          return next
        },
        { preventScrollReset: true, state },
      )
    },
    link(pathname: string) {
      return selected
        ? { pathname, search: new URLSearchParams({ branch: selected }).toString() }
        : pathname
    },
  }
}

export function customerDetailKey(
  api: ReturnType<typeof useOwnerApi>,
  customerId?: string,
  redemptionBranch?: string,
  includeProximity = false,
) {
  return [
    ...api.key,
    'customers',
    'detail',
    customerId,
    redemptionBranch,
    ...(includeProximity ? ['proximity'] : []),
  ] as const
}

export function useCustomerDetail(
  customerId?: string,
  redemptionBranch?: string,
  includeProximity = false,
) {
  const api = useOwnerApi()
  return useQuery<Schema['CustomerDetail'], ApiError>({
    queryKey: customerDetailKey(api, customerId, redemptionBranch, includeProximity),
    enabled: Boolean(customerId),
    queryFn: ({ signal }) =>
      api.request(`/my/customers/${customerId}`, {
        signal,
        params: {
          include_history: false,
          redemption_branch_id: redemptionBranch,
          include_proximity: includeProximity || undefined,
        },
      }),
  })
}

export function useBranchSubscription(branchId?: string) {
  const api = useOwnerApi()
  return useQuery<BranchSubscription | null, ApiError>({
    queryKey: [...api.key, 'branches', 'selected', branchId],
    enabled: !api.employee && Boolean(branchId),
    queryFn: async ({ signal }) => {
      const result = await api.request<PageResult<BranchSubscription>>(
        '/my/subscription/branches',
        {
          params: { branch_id: branchId, page_size: 1 },
          signal,
        },
      )
      return result.items[0] ?? null
    },
  })
}

export function useOwnerEntitlement() {
  const api = useOwnerApi()
  return useQuery<Schema['SubscriptionView'], ApiError>({
    queryKey: [...api.key, 'entitlement'],
    enabled: !api.employee,
    queryFn: ({ signal }) =>
      api.request('/my/subscription', { signal, params: { include_branches: false } }),
  })
}

export function branchName(
  branch: { branch_name: string; branch_name_ar?: string | null; branch_name_en?: string | null },
  language: ReturnType<typeof useOwnerApi>['language'],
) {
  return (
    businessText(
      { ar: branch.branch_name_ar, en: branch.branch_name_en, legacy: branch.branch_name },
      language,
    )?.text ?? branch.branch_name
  )
}

export function branchOperational(branch: Pick<BranchSubscription, 'is_active' | 'status'>) {
  return branch.is_active && hasCoverage(branch.status)
}

export function hasCoverage(status?: BranchSubscription['status']) {
  return status === 'ACTIVE' || status === 'TRIAL'
}

export function useCustomerReport(period: ReportPeriod) {
  const api = useOwnerApi()
  const { branchId, invalid } = useOwnerBranch()
  return useQuery<Schema['CustomersReport'], ApiError>({
    queryKey: [...api.key, 'analytics', 'customers', branchId, period],
    enabled: !api.employee && !invalid,
    queryFn: ({ signal }) =>
      api.request('/analytics/merchant/customers', {
        signal,
        params: { ...period, branch_id: branchId, page_size: 1 },
      }),
  })
}

export function useLoyaltyReport(period: ReportPeriod, includeTransactionCounts = false) {
  const api = useOwnerApi()
  const { branchId, invalid } = useOwnerBranch()
  return useQuery<Schema['LoyaltyReport'], ApiError>({
    queryKey: [...api.key, 'analytics', 'loyalty', branchId, period, includeTransactionCounts],
    enabled: !api.employee && !invalid,
    queryFn: ({ signal }) =>
      api.request('/analytics/merchant/loyalty', {
        signal,
        params: {
          ...period,
          branch_id: branchId,
          page_size: 1,
          include_transaction_counts: includeTransactionCounts,
        },
      }),
  })
}
