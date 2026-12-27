import { House } from 'lucide-react'
import { expect, test } from 'vitest'
import {
  visibleNavigation,
  workspaceNavigation,
  type NavigationItem,
} from '@/features/workspace/navigation'
import { fixtureIdentity } from '../fixtures/auth'

test('workspace navigation contains only working routes for the authenticated role', () => {
  const identity = fixtureIdentity('EMPLOYEE')
  expect(visibleNavigation(workspaceNavigation('SUPER_ADMIN'), identity)).toEqual([])
  const entries = visibleNavigation(workspaceNavigation('EMPLOYEE'), identity)
  expect(entries.map((item) => item.to)).toEqual(['/employee', '/employee/settings'])
  const authorized = visibleNavigation(workspaceNavigation('EMPLOYEE'), {
    ...identity,
    permissions: ['customers.view', 'rewards.redeem', 'loyalty.transactions.view'],
  })
  expect(authorized.map((item) => item.to)).toEqual([
    '/employee',
    '/employee/service',
    '/employee/customers',
    '/employee/transactions',
    '/employee/settings',
  ])
  expect(
    visibleNavigation(workspaceNavigation('EMPLOYEE'), { ...identity, is_active: false }),
  ).toEqual([])
})

test('navigation evaluates employee grants, tenant scope, and verified coverage independently', () => {
  const identity = { ...fixtureIdentity('EMPLOYEE'), permissions: ['customers.view'] }
  const parent = { to: '/employee/account', label: 'auth.account', icon: House }
  const item: NavigationItem = {
    to: '/employee/customers',
    label: 'Customers',
    icon: House,
    requiresCoverage: true,
    access: {
      roles: ['EMPLOYEE'],
      permissions: ['customers.view'],
      merchantId: 'fixture-merchant',
      branchId: 'fixture-branch',
    },
  }
  const items = [{ ...parent, children: [item] }]
  expect(visibleNavigation(items, identity)).toEqual([{ ...parent, children: [] }])
  expect(visibleNavigation(items, { ...identity, permissions: [] }, true)).toEqual([
    { ...parent, children: [] },
  ])
  expect(visibleNavigation(items, { ...identity, branch_id: 'different' }, true)).toEqual([
    { ...parent, children: [] },
  ])
  expect(visibleNavigation(items, identity, true)).toEqual(items)
})
