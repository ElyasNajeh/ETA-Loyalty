import { useIdentity, useSession } from '@/features/auth/context'
import { validEntityId } from '@/features/auth/contracts'
import { useQuery } from '@tanstack/react-query'
import type { ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { accountQueryKey } from '@/lib/api/query'

type Schemas = components['schemas']
export type Merchant = Schemas['MerchantResponse']
export type MerchantCreate = Schemas['MerchantCreate']
export type MerchantPatch = Schemas['MerchantAdminPatch']
export type Branch = Schemas['BranchResponse']
export type BranchCreate = Schemas['BranchCreate']
export type BranchPatch = Schemas['BranchUpdate']
export type Owner = Schemas['UserResponse']
export type OwnerPatch = Schemas['UserProfilePatch']
export type PasswordReplacement = Schemas['PasswordReplacement']
export type MerchantPage = Schemas['PaginatedResponse_MerchantResponse_']
export type BranchPage = Schemas['PaginatedResponse_BranchResponse_']
export type WorkingHours = NonNullable<Branch['working_hours']>

export const merchantsPath = '/admin/merchants'
export { validEntityId as validId }
export const merchantPath = (id: string) => `${merchantsPath}/${id}`
export const merchantApi = (id: string) => `/merchants/${id}`
export const branchApi = (merchant: string, branch?: string) =>
  `${merchantApi(merchant)}/branches${branch ? `/${branch}` : ''}`

export function useMerchant(merchantId: string) {
  const api = useMerchantsApi()
  return useQuery<Merchant, ApiError>({
    queryKey: api.detail(merchantId),
    enabled: validEntityId(merchantId),
    queryFn: ({ signal }) => api.request(merchantApi(merchantId), { signal }),
  })
}

export function useMerchantsApi() {
  const { id, merchant_id, branch_id } = useIdentity()
  const session = useSession()
  const scope = accountQueryKey({ userId: id, merchantId: merchant_id, branchId: branch_id })
  const root = [...scope, 'merchants'] as const
  return {
    request: session.request,
    branding: [...scope, 'merchant-brand'] as const,
    translationAvailability: [...root, 'translation-availability'] as const,
    lists: [...root, 'list'] as const,
    detail: (merchant: string) => [...root, 'detail', merchant] as const,
    owner: (merchant: string) => [...root, 'owner', merchant] as const,
    branches: (merchant: string) => [...root, 'branches', merchant] as const,
    branch: (merchant: string, branch: string) => [...root, 'branch', merchant, branch] as const,
    uploadLogo(merchant: string, file: File, owner = false) {
      const data = new FormData()
      data.set('file', file)
      return session.request<Merchant>(`${owner ? '/my/merchant' : merchantApi(merchant)}/logo`, {
        method: 'PUT',
        data,
      })
    },
  }
}
