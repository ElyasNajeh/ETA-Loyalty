import type { components } from '../../src/lib/api/generated'

type Schema = components['schemas']
export const east = 'd0300157-c06f-4492-a288-f20a5a669938'
export const west = 'e0300157-c06f-4492-a288-f20a5a669938'
export const employeeId = 'f0300157-c06f-4492-a288-f20a5a669938'
export const ownerDashboard: Schema['MerchantDashboard'] = {
  program_type: 'POINTS',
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

export const phaseTwoCustomer: Schema['CustomerListRow'] = {
  id: 'a1a00157-c06f-4492-a288-f20a5a669938',
  merchant_id: ownerEntitlement.merchant_id,
  full_name: 'Loyalty Member',
  phone: '+12025550183',
  is_active: true,
  registration_branch_id: east,
  points_balance: '9007199254740995',
  branch_name: 'East branch',
  branch_name_ar: ownerBranches[0]?.branch_name_ar ?? null,
  branch_name_en: 'East branch',
  created_at: '2026-12-24T15:30:00Z',
  updated_at: '2026-12-25T13:30:00Z',
}

export const phaseTwoLoyalty: Schema['SettingsResponse'] = {
  program_type: 'POINTS',
  merchant_id: ownerEntitlement.merchant_id,
  earning_mode: 'PURCHASE_BASED',
  purchase_amount_per_rule: '10.0000',
  points_per_rule: 2,
  rounding_mode: 'FLOOR',
  currency: 'ILS',
  minimum_purchase_amount: '0.0000',
  maximum_points_per_transaction: null,
  allow_cross_branch_redemption: true,
  version: 5,
  created_at: phaseTwoCustomer.created_at,
  updated_at: phaseTwoCustomer.updated_at,
}

const change = (current: number | string): Schema['Change'] => ({
  current,
  previous: null,
  absolute: null,
  percentage: null,
})

const activity: Schema['Activity'] = {
  program_type: 'POINTS',
  visits: change(2),
  earned_points: change(60),
  redeemed_points: change(10),
  redemptions: change(1),
  reversals: change(0),
  customers_served: 1,
  last_activity: null,
}

export const phaseTwoCustomerReport: Schema['CustomersReport'] = {
  period: ownerDashboard.period,
  new_customers: change(1),
  behavior: {
    total_customers: 1,
    returning_customers: 0,
    engaged_customers: 1,
    repeat_customers: 1,
    repeat_rate: '100.00',
    average_visits: '2.00',
    last_visit: null,
    active: 1,
    at_risk: 0,
    inactive: 0,
    never_visited: 0,
  },
  purchases: [],
  customers: fixturePage([]),
  registrations_by_branch: fixturePage([]),
  charts: [],
}

export const phaseTwoLoyaltyReport: Schema['LoyaltyReport'] = {
  period: ownerDashboard.period,
  outstanding_points: phaseTwoCustomer.points_balance ?? 0,
  activity,
  charts: [],
  rewards: fixturePage([]),
  transaction_counts: { EARN: 2, REDEEM: 1 },
}

export const phaseTwoBranchReport: Schema['PerformanceReport'] = {
  period: ownerDashboard.period,
  performance: fixturePage([
    {
      id: east,
      name: 'East branch',
      name_ar: ownerBranches[0]?.branch_name_ar ?? null,
      name_en: 'East branch',
      is_active: true,
      registrations: change(1),
      activity,
    },
  ]),
  weekdays: [],
  hours: [],
}

export const phaseTwoTransaction: Schema['TransactionResponse'] = {
  program_type: 'POINTS',
  id: '3a9e0000-c06f-4492-a288-f20a5a669938',
  customer_id: phaseTwoCustomer.id,
  merchant_id: ownerEntitlement.merchant_id,
  branch_id: east,
  actor_user_id: employeeId,
  branch_name: 'East branch',
  branch_name_en: 'East branch',
  actor_name: 'Fixture Employee',
  customer_name: phaseTwoCustomer.full_name,
  transaction_type: 'REDEEM',
  purchase_amount: null,
  currency: 'ILS',
  points_delta: -10,
  balance_before: '9007199254741005',
  balance_after: '9007199254740995',
  created_at: '2026-12-25T13:30:00Z',
  idempotency_key: employeeId,
  settings_snapshot: phaseTwoLoyalty,
  reversed_transaction_id: null,
  reversal_reason: null,
}

export const phaseTwoWallet: Schema['WalletStatus'] = {
  active: true,
  pass_created_at: phaseTwoCustomer.created_at,
  device_registration_reported: true,
  google: {
    available: true,
    class_created_at: phaseTwoCustomer.created_at,
    class_review: 'APPROVED',
    object_created_at: phaseTwoCustomer.created_at,
    object_provisioned: true,
    synchronization: 'current',
    last_save_link_at: null,
    last_reported_has_users: null,
  },
}

export const phaseThreeReward: Schema['RewardResponse'] = {
  program_type: 'POINTS',
  id: '09f775da-2126-45d3-aaf7-1c20021a1005',
  merchant_id: ownerEntitlement.merchant_id,
  name: 'Free coffee',
  name_ar: 'قهوة مجانية',
  name_en: 'Free coffee',
  description: 'One regular coffee',
  description_ar: 'قهوة عادية واحدة',
  description_en: 'One regular coffee',
  reward_type: 'FREE_ITEM',
  points_required: 9,
  reward_value: null,
  currency: null,
  image_path: null,
  is_active: true,
  created_at: phaseTwoCustomer.created_at,
  updated_at: phaseTwoCustomer.updated_at,
}

export const phaseThreeDesign: Schema['BranchDesignResponse'] = {
  has_stamp_image: false,
  program_type: 'POINTS',
  card_title: 'Fixture Card',
  card_title_ar: 'بطاقة المتجر',
  card_title_en: 'Fixture Card',
  background_color: '#1E3A5F',
  foreground_color: '#FFFFFF',
  label_color: '#FFFFFF',
  has_logo: false,
  has_strip_image: false,
  has_custom_logo: false,
  has_custom_strip: false,
  customized: false,
  updated_at: phaseTwoCustomer.updated_at,
}

export const phaseTwoDetail: Schema['CustomerDetail'] = {
  ...phaseTwoCustomer,
  loyalty_code: 'a'.repeat(32),
  branch_names: {
    [east]: {
      name: 'East branch',
      name_ar: phaseTwoCustomer.branch_name_ar,
      name_en: 'East branch',
    },
  },
  loyalty: {
    points_balance: phaseTwoCustomer.points_balance ?? 0,
    branch_balances: [
      {
        branch_id: east,
        points_balance: phaseTwoCustomer.points_balance ?? 0,
      },
    ],
    history: fixturePage([]),
    redemption_history: fixturePage([]),
    total_visits: 2,
    total_effective_earned_points: 60,
    total_effective_redeemed_points: 10,
    effective_redemption_count: 1,
    purchases_by_currency: [],
    visited_branch_ids: [east],
    redemption_branch_id: null,
    redeemable_balance: null,
    last_visit_at: phaseTwoCustomer.updated_at,
  },
}
