import type { Identity, Role } from '../../src/features/auth/contracts'

export function fixtureIdentity(role: Role = 'SUPER_ADMIN', id = 'fixture-admin'): Identity {
  return {
    id,
    username: id,
    email: `${id}@example.test`,
    full_name: `Test ${id}`,
    role,
    is_active: true,
    merchant_id: role === 'SUPER_ADMIN' ? null : 'fixture-merchant',
    branch_id: role === 'EMPLOYEE' ? 'fixture-branch' : null,
    permissions: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

export const problem = (code: string, fields?: Array<{ field: string; code: string }>) => ({
  code,
  message: 'Synthetic server detail',
  field_errors: fields,
})
