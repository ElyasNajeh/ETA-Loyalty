import { canAccess, type Identity } from '@/features/auth/contracts'

export const staffPermission = {
  customers: 'customers.view',
  register: 'customers.create',
  updateCustomer: 'customers.update',
  recover: 'customers.recover',
  earn: 'loyalty.earn',
  redeem: 'rewards.redeem',
  rewards: 'rewards.view',
  transactions: 'loyalty.transactions.view',
} as const

export function staffCan(identity: Identity, action: keyof typeof staffPermission) {
  return (
    identity.role === 'MERCHANT_OWNER' ||
    canAccess(identity, { roles: ['EMPLOYEE'], permissions: [staffPermission[action]] })
  )
}
