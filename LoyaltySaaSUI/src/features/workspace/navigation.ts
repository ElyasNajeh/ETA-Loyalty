import {
  CreditCard,
  House,
  Palette,
  ReceiptText,
  Store,
  UserRound,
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
  children?: readonly NavigationItem[]
}

export function workspaceNavigation(role: Role): readonly NavigationItem[] {
  const paths = workspacePaths(role)
  return [
    { to: paths.home, label: 'workspace.home', icon: House, access: { roles: [role] } },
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
            children: [
              { to: '/admin/subscriptions/pricing', label: 'workspace.pricing', icon: CreditCard },
            ],
          },
          {
            to: '/admin/payments',
            label: 'workspace.payments',
            icon: ReceiptText,
            access: { roles: [role] },
          },
        ]
      : []),
    {
      to: paths.account,
      label: 'auth.account',
      icon: UserRound,
      access: { roles: [role] },
      children: [{ to: paths.appearance, label: 'navigation.appearance', icon: Palette }],
    },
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
