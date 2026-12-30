import { describe, it, expect } from 'vitest'
import { hasRole, roleDefaultPath, userRoles } from './roles'

describe('role helpers (H10)', () => {
  it('uses secondary roles as well as the primary role', () => {
    const u = { role: 'user', roles: ['developer'] }
    expect(hasRole(u, 'developer')).toBe(true)
    expect(hasRole(u, 'admin')).toBe(false)
    expect(userRoles(u)).toEqual(['user', 'developer'])
  })

  it('falls back to the primary role when roles is missing or empty', () => {
    expect(hasRole({ role: 'admin' }, 'admin')).toBe(true)
    expect(hasRole({ role: 'admin', roles: [] }, 'admin')).toBe(true)
    expect(userRoles({ role: 'staff', roles: null })).toEqual(['staff'])
    expect(hasRole(null, 'admin')).toBe(false)
  })

  it('cmdb_manager lands on /cmdb/items, not the missing /cmdb route', () => {
    expect(roleDefaultPath('cmdb_manager')).toBe('/cmdb/items')
    expect(roleDefaultPath({ role: 'user', roles: ['cmdb_manager'] })).toBe('/cmdb/items')
  })

  it('picks the highest-privilege built-in role', () => {
    expect(roleDefaultPath({ role: 'user', roles: ['developer', 'admin'] })).toBe('/admin')
    expect(roleDefaultPath({ role: 'user', roles: ['staff', 'developer'] })).toBe('/workflows')
    expect(roleDefaultPath({ role: 'user', roles: ['staff'] })).toBe('/tasks')
    expect(roleDefaultPath({ role: 'user', roles: [] })).toBe('/offerings')
  })

  it('gives custom-role-only users an authenticated landing page', () => {
    expect(roleDefaultPath('custom_auditor')).toBe('/workflows')
    expect(roleDefaultPath({ role: 'custom_auditor', roles: [] })).toBe('/workflows')
  })
})
