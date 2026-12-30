/**
 * H10: role helpers for multi-role and custom-role users.
 *
 * The backend allows a primary `role` plus a list of secondary/custom roles in
 * `roles` (see backend has_role()). The UI used to check only `user.role`, so a
 * user with primary role "user" and secondary role "developer" (or a custom
 * role) saw no Develop/Admin/CMDB menus and was redirected away from those
 * routes. These helpers treat both sources as the user's effective roles.
 */
export interface RoleUser {
  role?: string | null
  roles?: string[] | null
}

/** All effective roles: the primary role first, then any secondary roles. */
export const userRoles = (user: RoleUser | string | null | undefined): string[] => {
  if (!user) return []
  if (typeof user === 'string') return user ? [user] : []
  const out: string[] = []
  if (user.role) out.push(user.role)
  for (const r of user.roles || []) {
    if (r && !out.includes(r)) out.push(r)
  }
  return out
}

/** True when the user has at least one of the wanted roles. */
export const hasRole = (user: RoleUser | null | undefined, ...wanted: string[]): boolean => {
  const roles = userRoles(user)
  return wanted.some((r) => roles.includes(r))
}

const BUILTIN_ORDER = ['admin', 'developer', 'cmdb_manager', 'staff', 'user']

/**
 * Landing route for a user (or a role name). Picks the highest-privilege
 * built-in role the user has. `cmdb_manager` lands on `/cmdb/items` because
 * there is no `/cmdb` route (the old value caused a redirect loop). Custom-role
 * users land on `/workflows`, an authenticated page.
 */
export const roleDefaultPath = (userOrRole: RoleUser | string | null | undefined): string => {
  const roles = userRoles(userOrRole)
  const pick = BUILTIN_ORDER.find((r) => roles.includes(r))
  switch (pick) {
    case 'admin': return '/admin'
    case 'developer': return '/workflows'
    case 'cmdb_manager': return '/cmdb/items'
    case 'staff': return '/tasks'
    case 'user': return '/offerings'
    default: return '/workflows'
  }
}
