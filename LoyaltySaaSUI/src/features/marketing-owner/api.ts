import { useQuery } from '@tanstack/react-query'
import type { ReportPeriod } from '@/features/dashboard/period'
import { useOwnerApi, type Schema } from '@/features/merchant-workspace/api'
import type { ApiError } from '@/lib/api/errors'
import { businessText } from '@/lib/format'

export type Campaign = Schema['CampaignView']
export type CampaignDetail = Schema['CampaignDetail']
export const deliveryProviders = ['GOOGLE', 'APPLE', 'BOTH'] as const
export type Provider = (typeof deliveryProviders)[number]

const deliveryBlockers = {
  APPLE_WALLET_DISABLED: 'applePassUpdatesDisabled',
  GOOGLE_WALLET_DISABLED: 'googleWalletDisabled',
  APPLE_PROMOTIONS_DISABLED: 'applePromotionsDisabled',
  GOOGLE_PROMOTIONS_DISABLED: 'googlePromotionsDisabled',
} as const

function blockerLabel(code?: string | null) {
  return (
    Object.entries(deliveryBlockers).find(([key]) => key === code)?.[1] ?? 'providerUnavailable'
  )
}

export function deliveryAvailability(
  provider: Provider,
  policy: Schema['MarketingPolicy'] | undefined,
  audience?: Schema['AudiencePreview'],
) {
  const canApple =
    policy?.apple_marketing_supported &&
    !policy.apple_delivery_blocker &&
    !audience?.apple_delivery_blocker
  const canGoogle = policy && !policy.google_delivery_blocker && !audience?.google_delivery_blocker
  return (['GOOGLE', 'APPLE'] as const)
    .filter((channel) => provider === 'BOTH' || channel === provider)
    .map((channel) => {
      const counts =
        channel === 'APPLE'
          ? [audience?.apple_registered_customers, audience?.apple_marketing_eligible_customers]
          : [
              audience?.google_reported_saved_customers,
              audience?.google_marketing_eligible_customers,
            ]
      const available = channel === 'APPLE' ? canApple : canGoogle
      const blocker =
        channel === 'APPLE'
          ? (audience?.apple_delivery_blocker ?? policy?.apple_delivery_blocker)
          : (audience?.google_delivery_blocker ?? policy?.google_delivery_blocker)
      const reason = !policy
        ? 'checkingDelivery'
        : !policy.marketing_enabled
          ? 'marketingDisabled'
          : !available
            ? blockerLabel(blocker)
            : !audience
              ? 'checkingDelivery'
              : !counts[0]
                ? 'noWalletCards'
                : !counts[1]
                  ? 'noEligible'
                  : undefined
      return { channel, reason }
    })
}
export const campaignStatuses = [
  'DRAFT',
  'SCHEDULED',
  'SENDING',
  'COMPLETED',
  'FAILED',
  'CANCELLED',
] as const
export const notificationStatuses = [
  'PENDING',
  'PROCESSING',
  'ACCEPTED',
  'FAILED',
  'SKIPPED',
] as const
export function campaignTitle(
  campaign: Pick<Campaign, 'title' | 'title_ar' | 'title_en' | 'name'>,
  language: 'ar' | 'en',
) {
  return (
    campaign.name ??
    businessText({ ar: campaign.title_ar, en: campaign.title_en, legacy: campaign.title }, language)
      ?.text ??
    campaign.title
  )
}
export function useMarketingPolicy() {
  const api = useOwnerApi()
  return useQuery<Schema['MarketingPolicy'], ApiError>({
    queryKey: [...api.key, 'marketing', 'policy'],
    queryFn: ({ signal }) => api.request('/my/marketing/policy', { signal }),
  })
}
export function useMarketingReport(
  branchId?: string,
  period: ReportPeriod = { preset: 'LAST_30_DAYS' },
  breakdown = false,
) {
  const api = useOwnerApi()
  const params = { ...period, branch_id: branchId, include_breakdown: breakdown }
  return useQuery<Schema['MarketingOverview'], ApiError>({
    queryKey: [...api.key, 'analytics', 'marketing', params],
    queryFn: ({ signal }) => api.request('/analytics/merchant/marketing', { signal, params }),
  })
}

export function campaignBranchNames(campaign: Campaign, language: 'ar' | 'en') {
  return Object.values(campaign.target_branches ?? {}).map(
    (branch) =>
      businessText({ ar: branch.name_ar, en: branch.name_en, legacy: branch.name }, language)
        ?.text ?? branch.name,
  )
}
