import type { Language } from '@/features/preferences/preferences'
import { apiResourceUrl } from '@/lib/api/config'
import { businessText } from '@/lib/format'
import type { Schema } from './api'

export const rewardTypes = [
  'FREE_ITEM',
  'VOUCHER',
  'PERCENTAGE_DISCOUNT',
  'FIXED_DISCOUNT',
  'CUSTOM',
] as const

export function rewardName(
  reward: Pick<Schema['RewardResponse'], 'name' | 'name_ar' | 'name_en'>,
  language: Language,
) {
  return (
    businessText({ ar: reward.name_ar, en: reward.name_en, legacy: reward.name }, language)?.text ??
    reward.name
  )
}

export function rewardImage(reward: Schema['RewardResponse']) {
  return reward.image_path
    ? `${apiResourceUrl(`/my/rewards/${reward.id}/image`)}?v=${encodeURIComponent(reward.updated_at)}`
    : undefined
}
