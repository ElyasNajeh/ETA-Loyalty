const stamp = '2026-12-24T10:00:00Z'
const prior = '2026-12-17T10:00:00Z'
export const dashboardMerchant = '180be3eb-c73e-4554-9026-552f19dd6390'
export const dashboardBranch = '09757338-f190-4057-9168-fbcd1ed571dc'
export const dashboardPayment = '61a0a303-33dc-4a7a-bdeb-7875e7880f4e'
const change = (current: number | string, previous: number | string = 0) => ({
  current,
  previous,
  absolute: null,
  percentage: null,
})
const series = (metric: string, values: [number | string, number | string], currency?: string) => ({
  metric,
  granularity: 'day',
  truncated: false,
  points: values.map((value, index) => ({ bucket: index ? stamp : prior, value, currency })),
})
const period = {
  current: { start: '2026-11-25T22:00:00Z', end: stamp },
  timezone: 'Asia/Hebron',
  as_of: stamp,
}
export const dashboard = {
  '/analytics/admin/overview': {
    period,
    merchants: 12,
    active_merchants: 9,
    inactive_merchants: 3,
    branches: 22,
    active_branches: 18,
    inactive_branches: 4,
    customer_records: 127,
    new_customer_records: change(8),
    new_merchants: change(3),
    revenue: change('600.00', '300.00'),
    activity: {
      customers_served: 26,
      visits: change(31),
      earned_points: change('9007199254740993'),
      redeemed_points: change(17),
      redemptions: change(4),
      reversals: change(1),
    },
  },
  '/analytics/admin/dashboard/finance': {
    period,
    revenue: change('600.00', '300.00'),
    payment_count: 1,
    average_payment: '600.00',
    paid_activations: 1,
    renewals: 1,
    by_plan: { ANNUAL: '600.00', SEMI_ANNUAL: '0.00', LEGACY_UNALLOCATED: '0.00' },
    by_method: { CASH: '600.00', BANK_TRANSFER: '0.00' },
    charts: [
      series('subscription_revenue', ['250.00', '350.00'], 'USD'),
      series('paid_activations', [0, 1]),
      series('renewals', [1, 0]),
    ],
    recent: [
      {
        id: dashboardPayment,
        batch: true,
        paid_at: stamp,
        name: 'Cedar Market',
        name_ar: 'سوق الأرز',
        name_en: 'Cedar Market',
        amount: '600.00',
        payment_method: 'CASH',
      },
    ],
  },
  '/analytics/admin/dashboard/usage': {
    period,
    current_points: 200,
    merchant_activity: [
      {
        merchant_id: dashboardMerchant,
        name: 'Cedar Market',
        name_ar: 'سوق الأرز',
        name_en: 'Cedar Market',
        customers: 15,
        effective_visits: 21,
      },
    ],
    business_types: [{ name: 'Grocery', name_ar: 'بقالة', name_en: 'Grocery', count: 2 }],
    charts: [
      series('new_merchants', [1, 2]),
      series('new_branches', [1, 1]),
      series('new_customer_records', [3, 5]),
      series('visits', [12, 19]),
      series('earned_points', [9, 1]),
      series('redeemed_points', [1, 2]),
      series('redemptions', [1, 2]),
    ],
    recent_registrations: [
      {
        merchant_id: dashboardMerchant,
        branch_id: dashboardBranch,
        name: 'North Branch',
        name_ar: 'الفرع الشمالي',
        name_en: 'North Branch',
        at: stamp,
      },
    ],
  },
  '/analytics/admin/dashboard/coverage': {
    as_of: stamp,
    statuses: { ACTIVE: 9, TRIAL: 4, EXPIRED: 2, INACTIVE: 7 },
    plans: { ANNUAL: 6, SEMI_ANNUAL: 3, TRIAL: 4 },
    disabled_branches: 4,
    prepaid_branches: 2,
    trial_endings: 1,
    upcoming: { 1: 0, 3: 1, 7: 1, 14: 2, 30: 3 },
    attention: [
      {
        merchant_id: dashboardMerchant,
        branch_id: dashboardBranch,
        status: 'EXPIRED',
        coverage_ends_at: stamp,
        name: 'Cedar Market',
        name_ar: 'سوق الأرز',
        name_en: 'Cedar Market',
        branch_name: 'North Branch',
        branch_name_ar: 'الفرع الشمالي',
        branch_name_en: 'North Branch',
        whatsapp_phone: '+970599123456',
      },
    ],
  },
  '/admin/wallet/summary': {
    apple_enabled: false,
    apple_configured: true,
    apple_ready: false,
    google_enabled: false,
    google_configured: false,
    google_ready: false,
    worker_status: 'UNKNOWN',
    apple_registered: 2,
    google_records: 4,
    pending: 0,
    failed: 1,
    last_completed_at: null,
  },
  '/admin/marketing/summary': {
    states: { SCHEDULED: 2, FAILED: 1 },
    recipient_states: { ACCEPTED: 0 },
  },
}
