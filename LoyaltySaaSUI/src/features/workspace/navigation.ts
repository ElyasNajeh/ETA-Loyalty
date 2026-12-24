import {
  CreditCard,
  House,
  Megaphone,
  Palette,
  ReceiptText,
  Store,
  Settings,
  UserRound,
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
}

export function workspaceNavigation(role: Role): readonly NavigationItem[] {
  const paths = workspacePaths(role)
  return [
    {
      to: paths.home,
      label: role === 'SUPER_ADMIN' ? 'workspace.dashboard' : 'workspace.home',
      icon: House,
      access: { roles: [role] },
    },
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
    ...(role === 'SUPER_ADMIN'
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
