import { useQuery } from '@tanstack/react-query'
import { useIdentity, useSession } from '@/features/auth/context'
import { usePreferences } from '@/features/preferences/context'
import type { components } from '@/lib/api/generated'
import { accountQueryKey } from '@/lib/api/query'
import { businessText } from '@/lib/format'

type Merchant = components['schemas']['OwnerWorkspaceMerchant']
type EmployeeNames = components['schemas']['EmployeeWorkspaceNames']
type DisplayName = EmployeeNames['merchant']

export function useWorkspaceBranding() {
  const identity = useIdentity()
  const session = useSession()
  const { preferences } = usePreferences()
  const scope = accountQueryKey({
    userId: identity.id,
    merchantId: identity.merchant_id,
    branchId: identity.branch_id,
  })
  const owner = useQuery({
    queryKey: [...scope, 'merchant-brand'],
    enabled: identity.role === 'MERCHANT_OWNER',
    refetchOnWindowFocus: true,
    queryFn: ({ signal }) => session.request<Merchant>('/my/merchant', { signal }),
  })
  const employee = useQuery({
    queryKey: [...scope, 'employee-workspace-names'],
    enabled: identity.role === 'EMPLOYEE',
    refetchOnWindowFocus: true,
    queryFn: ({ signal }) => session.request<EmployeeNames>('/my/merchant/branding', { signal }),
  })
  const localizedName = (value?: DisplayName | null) =>
    value &&
    businessText({ ar: value.name_ar, en: value.name_en, legacy: value.name }, preferences.language)
  const merchant = localizedName(owner.data ?? employee.data?.merchant)
  const branch = localizedName(employee.data?.branch)
  const retry = identity.role === 'EMPLOYEE' ? employee.refetch : owner.refetch
  return {
    merchantName: merchant?.text,
    branchName: branch?.text,
    ownerMerchant: owner.data,
    programType: owner.data?.program_type ?? employee.data?.program_type,
    pending:
      identity.role === 'MERCHANT_OWNER'
        ? owner.isPending
        : identity.role === 'EMPLOYEE' && employee.isPending,
    error: owner.error ?? employee.error,
    retry: () => {
      void retry()
    },
  }
}

export type WorkspaceBranding = ReturnType<typeof useWorkspaceBranding>
