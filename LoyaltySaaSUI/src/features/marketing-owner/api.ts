import { useQuery } from '@tanstack/react-query'
import type { ReportPeriod } from '@/features/dashboard/period'
import { useOwnerApi, type Schema } from '@/features/merchant-workspace/api'
import type { ApiError } from '@/lib/api/errors'
import { businessText } from '@/lib/format'

export type Campaign = Schema['CampaignView']
export type CampaignDetail = Schema['CampaignDetail']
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
