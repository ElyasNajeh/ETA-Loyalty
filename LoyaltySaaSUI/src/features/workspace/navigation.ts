import {
  CreditCard,
  ChartNoAxesCombined,
  Gift,
  House,
  List,
  Megaphone,
  Palette,
  ReceiptText,
  Store,
  Settings,
  UserRound,
  Users,
  Coins,
  WalletCards,
  type LucideIcon,
} from 'lucide-react'
import { canAccess, workspacePaths, type Identity, type Role } from '@/features/auth/contracts'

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
            planned: true,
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
            planned: true,
          },
          { to: '/merchant/loyalty', label: 'workspace.ownerLoyalty', icon: Coins, planned: true },
          {
            to: '/merchant/transactions',
            label: 'workspace.ownerTransactions',
            icon: List,
            planned: true,
          },
          { to: '/merchant/rewards', label: 'workspace.ownerRewards', icon: Gift, planned: true },
          { to: '/merchant/card', label: 'workspace.ownerCard', icon: WalletCards, planned: true },
          {
            to: '/merchant/marketing',
            label: 'workspace.marketing',
            icon: Megaphone,
            planned: true,
          },
          { to: '/merchant/subscription', label: 'workspace.ownerSubscription', icon: CreditCard },
          {
            to: '/merchant/settings',
            label: 'workspace.settings',
            icon: Settings,
            access: { roles: [role] },
            children: [
              { to: paths.account, label: 'auth.account', icon: UserRound },
              { to: paths.appearance, label: 'navigation.appearance', icon: Palette },
            ],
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
            to: paths.account,
            label: 'auth.account',
            icon: UserRound,
            access: { roles: [role] },
            children: [{ to: paths.appearance, label: 'navigation.appearance', icon: Palette }],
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
