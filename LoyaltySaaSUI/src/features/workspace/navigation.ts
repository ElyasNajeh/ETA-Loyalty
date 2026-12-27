import {
  CreditCard,
  ChartNoAxesCombined,
  Gift,
  House,
  List,
  Megaphone,
  ReceiptText,
  Store,
  ScanLine,
  Settings,
  Users,
  Coins,
  WalletCards,
  type LucideIcon,
} from 'lucide-react'
import { canAccess, workspacePaths, type Identity, type Role } from '@/features/auth/contracts'

import { staffPermission } from '@/features/merchant-workspace/staff-access'

export interface NavigationItem {
  to: string
  label: string
  icon: LucideIcon
  access?: Parameters<typeof canAccess>[1]
  requiresCoverage?: boolean
  descendants?: boolean
  related?: readonly string[]
  children?: readonly NavigationItem[]
  planned?: boolean
}

export function workspaceNavigation(role: Role): readonly NavigationItem[] {
  const paths = workspacePaths(role)
  return [
    {
      to: paths.home,
      label: role === 'EMPLOYEE' ? 'workspace.home' : 'workspace.dashboard',
      icon: House,
      access: { roles: [role] },
    },
    ...(role === 'MERCHANT_OWNER'
      ? [
          {
            to: '/merchant/analytics',
            label: 'workspace.ownerAnalytics',
            icon: ChartNoAxesCombined,
          },
          {
            to: '/merchant/branches',
            label: 'workspace.ownerBranches',
            icon: Store,
            descendants: true,
          },
          {
            to: '/merchant/employees',
            label: 'workspace.ownerEmployees',
            icon: Users,
            descendants: true,
          },
          {
            to: '/merchant/customers',
            label: 'workspace.ownerCustomers',
            icon: Users,
            descendants: true,
          },
          { to: '/merchant/service', label: 'workspace.quickService', icon: ScanLine },
          { to: '/merchant/loyalty', label: 'workspace.ownerLoyalty', icon: Coins },
          {
            to: '/merchant/rewards',
            label: 'workspace.ownerRewards',
            icon: Gift,
            descendants: true,
          },
          { to: '/merchant/card', label: 'workspace.ownerCard', icon: WalletCards },
          {
            to: '/merchant/marketing',
            label: 'workspace.marketing',
            icon: Megaphone,
            descendants: true,
          },
          {
            to: '/merchant/transactions',
            label: 'workspace.ownerTransactions',
            icon: List,
          },
          { to: '/merchant/subscription', label: 'workspace.ownerSubscription', icon: CreditCard },
          {
            to: '/merchant/settings',
            label: 'workspace.settings',
            icon: Settings,
            access: { roles: [role] },
          },
        ].map((item) => ({ ...item, access: { roles: [role] } }))
      : []),
    ...(role === 'SUPER_ADMIN'
      ? [
          {
            to: '/admin/merchants',
            label: 'workspace.merchants',
            icon: Store,
            access: { roles: [role] },
            descendants: true,
          },
          {
            to: '/admin/subscriptions',
            label: 'workspace.subscriptions',
            icon: CreditCard,
            access: { roles: [role] },
            descendants: true,
          },
          {
            to: '/admin/payments',
            label: 'workspace.payments',
            icon: ReceiptText,
            access: { roles: [role] },
          },
          {
            to: '/admin/wallet',
            label: 'workspace.wallet',
            icon: WalletCards,
            access: { roles: [role] },
          },
          {
            to: '/admin/marketing',
            label: 'workspace.marketing',
            icon: Megaphone,
            access: { roles: [role] },
          },
          {
            to: '/admin/settings',
            label: 'workspace.settings',
            icon: Settings,
            descendants: true,
            related: [paths.account],
            access: { roles: [role] },
          },
        ]
      : []),
    ...(role !== 'EMPLOYEE'
      ? []
      : [
          {
            to: '/employee/service',
            label: 'workspace.quickService',
            icon: ScanLine,
            access: {
              anyPermission: [
                staffPermission.earn,
                staffPermission.redeem,
                staffPermission.register,
              ],
            },
          },
          {
            to: '/employee/customers',
            label: 'workspace.ownerCustomers',
            icon: Users,
            descendants: true,
            access: { permissions: [staffPermission.customers] },
          },
          {
            to: '/employee/rewards',
            label: 'workspace.ownerRewards',
            icon: Gift,
            access: { permissions: [staffPermission.rewards] },
          },
          {
            to: '/employee/transactions',
            label: 'workspace.ownerTransactions',
            icon: List,
            access: { permissions: [staffPermission.transactions] },
          },
          {
            to: '/employee/settings',
            label: 'workspace.settings',
            icon: Settings,
            related: [paths.account, paths.appearance],
          },
        ]),
  ]
}

export function visibleNavigation(
  items: readonly NavigationItem[],
  identity: Identity,
  covered?: boolean,
): NavigationItem[] {
  return items
    .filter(
      ({ access, requiresCoverage }) =>
        canAccess(identity, access ?? {}) && (!requiresCoverage || covered === true),
    )
    .map((item) =>
      item.children
        ? { ...item, children: visibleNavigation(item.children, identity, covered) }
        : item,
    )
}
