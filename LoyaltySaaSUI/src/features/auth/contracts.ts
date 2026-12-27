import type { components } from '@/lib/api/generated'
import { ApiError } from '@/lib/api/errors'

export type Identity = components['schemas']['IdentityResponse']
export type Role = components['schemas']['RoleName']
export type LoginInput = components['schemas']['LoginRequest']
export type PasswordInput = components['schemas']['ChangePasswordRequest']
export type ProfileInput = components['schemas']['UpdateOwnProfile']
export type EmailChangeStart = components['schemas']['StartEmailChange']
export type EmailChangeCode = components['schemas']['VerifyEmailChange']
export type EmailChangeSent = components['schemas']['EmailChangeSent']
export type EmailChangeVerified = components['schemas']['EmailChangeVerified']

export const portals = {
  SUPER_ADMIN: '/admin',
  MERCHANT_OWNER: '/merchant',
  EMPLOYEE: '/employee',
} satisfies Record<Role, string>
export const validEntityId = (id: string | undefined): id is string =>
  Boolean(id && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id))

export function workspacePaths(role: Role) {
  const home = portals[role]
  const account = `${home}/account`
  return { home, account, appearance: `${account}/appearance` }
}

export const isExpired = (error: unknown) =>
  error instanceof ApiError &&
  error.info.status === 401 &&
  error.info.code === 'AUTHENTICATION_REQUIRED'

export const isCoverageError = (error: unknown) =>
  error instanceof ApiError && error.info.status === 403 && error.messageKey === 'api.subscription'

export function sameScope(first: Identity, second: Identity) {
  return (
    first.id === second.id &&
    first.role === second.role &&
    first.merchant_id === second.merchant_id &&
    first.branch_id === second.branch_id
  )
}

export function safeDestination(value: unknown, role: Role) {
  const paths = workspacePaths(role)
  if (typeof value !== 'string' || /[\\%\s?#]/u.test(value)) return paths.home
  if (role === 'MERCHANT_OWNER') {
    const parts = value.split('/')
    const [, , section, detail] = parts
    if (
      [
        '/merchant/branches',
        '/merchant/employees',
        '/merchant/employees/new',
        '/merchant/subscription',
        '/merchant/settings',
        '/merchant/customers',
        '/merchant/loyalty',
        '/merchant/transactions',
        '/merchant/analytics',
        '/merchant/rewards',
        '/merchant/rewards/new',
        '/merchant/card',
        '/merchant/service',
        '/merchant/marketing',
        '/merchant/marketing/new',
      ].includes(value)
    )
      return value
    if (
      parts[1] === 'merchant' &&
      section === 'marketing' &&
      validEntityId(detail) &&
      (parts.length === 4 || (parts.length === 5 && parts[4] === 'edit'))
    )
      return value
    if (
      value.startsWith('/merchant/') &&
      parts.length === 4 &&
      (section === 'employees' ||
        section === 'branches' ||
        section === 'customers' ||
        section === 'rewards') &&
      validEntityId(detail)
    )
      return value
  }
  if (
    role === 'EMPLOYEE' &&
    ([
      '/employee/customers',
      '/employee/service',
      '/employee/rewards',
      '/employee/transactions',
      '/employee/settings',
    ].includes(value) ||
      (value.startsWith('/employee/customers/') &&
        value.split('/').length === 4 &&
        validEntityId(value.split('/')[3])))
  )
    return value
  if (
    role === 'SUPER_ADMIN' &&
    [
      '/admin/merchants',
      '/admin/merchants/new',
      '/admin/subscriptions',
      '/admin/subscriptions/pricing',
      '/admin/settings',
      '/admin/settings/pricing',
      '/admin/settings/appearance',
      '/admin/wallet',
      '/admin/marketing',
      '/admin/payments',
    ].includes(value)
  )
    return value
  if (role === 'SUPER_ADMIN' && value.startsWith('/admin/merchants/')) {
    const [, , , merchant, tab, branch, action, extra] = value.split('/')
    const parts = value.split('/')
    if (
      validEntityId(merchant) &&
      tab === 'subscription' &&
      branch === 'branches' &&
      validEntityId(action) &&
      (parts.length === 7 ||
        (parts.length === 8 && ['history', 'payments'].some((item) => item === extra)))
    )
      return value
    if (
      validEntityId(merchant) &&
      extra === undefined &&
      ((branch === undefined &&
        (tab === undefined || ['edit', 'owner', 'branches'].includes(tab))) ||
        (tab === 'subscription' &&
          action === undefined &&
          (branch === undefined || ['payments', 'history'].includes(branch))) ||
        (tab === 'branches' &&
          ((branch === 'new' && action === undefined) ||
            (validEntityId(branch) && action === 'edit'))))
    )
      return value
  }
  return Object.values(paths).includes(value) ? value : paths.home
}

export function canAccess(
  identity: Identity,
  rule: {
    roles?: readonly Role[]
    permissions?: readonly string[]
    anyPermission?: readonly string[]
    merchantId?: string
    branchId?: string
  },
) {
  return (
    identity.is_active &&
    (!rule.roles || rule.roles.includes(identity.role)) &&
    (!rule.permissions || rule.permissions.every((code) => identity.permissions?.includes(code))) &&
    (!rule.anyPermission ||
      rule.anyPermission.some((code) => identity.permissions?.includes(code))) &&
    (rule.merchantId === undefined || identity.merchant_id === rule.merchantId) &&
    (rule.branchId === undefined || identity.branch_id === rule.branchId)
  )
}
