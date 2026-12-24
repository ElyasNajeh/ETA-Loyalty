import { useIdentity, useSession } from '@/features/auth/context'
import type { components } from '@/lib/api/generated'
import { accountQueryKey } from '@/lib/api/query'
import type { PageResult } from '@/components/shared/data-table'

type Schemas = components['schemas']
export type Pricing = Schemas['SettingsView']
export type SubscriptionRow = Schemas['BranchSubscriptionRow']
export type SubscriptionSummary = Schemas['SubscriptionWorkspaceSummary']
export type Workspace = Schemas['BranchSubscriptionWorkspace']
export type Period = Schemas['PeriodView']
export type CoverageBranch = Schemas['CoverageBranch']
export type Payment = Schemas['PlatformPaymentView']
export type PaymentSummary = Schemas['PaymentSummary']
export type CheckoutQuote = Schemas['QuoteView']
export type TrialPreview = Schemas['TrialPreview']
export type Purchase = Schemas['PurchaseRequest']
export type Trial = Schemas['TrialSelection']
export type Extension = Schemas['TrialExtension']
export type Confirmation = Schemas['PaymentConfirmation']
export type Confirmed = Schemas['ConfirmedPurchase']
export type PaymentMethod = Schemas['PaymentMethod']
export type PaidPlan = Purchase['subscription_type']
export type { PageResult }

export const base = '/subscriptions'
export const billingPath = '/admin/subscriptions'
export const paymentsPath = '/admin/payments'
export const merchantBillingPath = (merchant: string) => `/admin/merchants/${merchant}/subscription`
export const merchantBillingApi = (merchant: string) => `/merchants/${merchant}/subscription`
export const branchBillingPath = (merchant: string, branch: string) =>
  `${merchantBillingPath(merchant)}/branches/${branch}`

export function useBillingApi() {
  const { id, merchant_id, branch_id } = useIdentity()
  const session = useSession()
  const root = [
    ...accountQueryKey({ userId: id, merchantId: merchant_id, branchId: branch_id }),
    'subscriptions',
  ] as const
  return {
    request: session.request,
    prices: [...root, 'settings'] as const,
    statusLists: [...root, 'merchant-statuses'] as const,
    summary: [...root, 'summary'] as const,
    payments: [...root, 'payments'] as const,
    periods: [...root, 'periods'] as const,
    merchant: (merchant: string) => [...root, 'merchant', merchant] as const,
  }
}
