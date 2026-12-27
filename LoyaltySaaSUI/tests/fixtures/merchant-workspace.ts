import type { components } from '../../src/lib/api/generated'

type Schema = components['schemas']
export const east = 'd0300157-c06f-4492-a288-f20a5a669938'
export const west = 'e0300157-c06f-4492-a288-f20a5a669938'
export const employeeId = 'f0300157-c06f-4492-a288-f20a5a669938'
export const ownerDashboard: Schema['MerchantDashboard'] = {
  period: {
    preset: 'LAST_30_DAYS',
    current: { start: '2026-12-01T00:00:00Z', end: '2026-12-27T00:00:00Z' },
    previous: null,
    as_of: '2026-12-27T00:00:00Z',
    timezone: 'Asia/Hebron',
    granularity: 'day',
  },
  total_customers: 0,
  new_customers: 0,
  earned_points: 0,
  redeemed_points: 0,
  total_transactions: 0,
  active_branches: 2,
  charts: [],
  recent_transactions: [],
  alerts: [],
}

export const ownerBranches: Schema['OwnerBranchSubscription'][] = [
  {
    branch_id: east,
    branch_name: 'East branch',
    branch_name_en: 'East branch',
    branch_name_ar: 'الفرع الشرقي',
    address: 'East Road',
    address_en: 'East Road',
    address_ar: 'الطريق الشرقي',
    phone: '+12025550132',
    is_active: true,
    status: 'TRIAL',
    subscription_type: 'TRIAL',
    starts_at: '2026-12-22T00:00:00Z',
    expires_at: '2027-01-05T00:00:00Z',
    coverage_ends_at: '2027-01-05T00:00:00Z',
    prepaid_starts_at: null,
    remaining_days: 9,
  },
  {
    branch_id: west,
    branch_name: 'West branch',
    branch_name_en: 'West branch',
    branch_name_ar: 'الفرع الغربي',
    address: 'West Road',
    address_en: 'West Road',
    address_ar: 'الطريق الغربي',
    phone: null,
    is_active: true,
    status: 'EXPIRED',
    subscription_type: 'ANNUAL',
    starts_at: '2025-12-21T00:00:00Z',
    expires_at: '2026-12-21T00:00:00Z',
    coverage_ends_at: '2026-12-21T00:00:00Z',
    prepaid_starts_at: null,
    remaining_days: 0,
  },
]

export const ownerEntitlement: Schema['SubscriptionView'] = {
  business_timezone: 'Asia/Hebron',
  merchant_id: 'b0300157-c06f-4492-a288-f20a5a669938',
  status: 'TRIAL',
  period: null,
  coverage_ends_at: '2027-01-05T00:00:00Z',
  remaining_days: 9,
  covered_branches: [],
}

export function fixturePage<Row>(items: Row[], page_size = 20) {
  return { items, page: 1, page_size, total_pages: items.length ? 1 : 0, total: items.length }
}
