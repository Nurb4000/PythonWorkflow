# User Management

**Version:** 1.0+  
**Last Updated:** 2026-08-25

---

## Overview

Manage users, groups, and permissions for the system. Users authenticate via local credentials or LDAP (if configured). Groups enable role-based access control.

### Access
- **Admin:** `/admin/users` — Full user management
- **Developer/Staff:** Limited to own profile

---

## User Roles

| Role | Permissions |
|------|-------------|
| **Admin** | Full system access, user management, settings, deployments |
| **Developer** | Create/edit workflows and forms, manage own content |
| **Staff** | View workflows, submit forms, view own tasks |
| **User** | View published workflows, submit forms, view own tasks |

### Role Assignment

Users are assigned one primary role. Additional group memberships provide granular permissions.

**Set role:** Admin → Users → Edit user → Role dropdown

---

## User Lifecycle

```
Create → Active → Deactivated → Deleted (soft)
                ↑
           Reactivated
```

- **Active:** Can log in and use the system
- **Deactivated:** Cannot log in, data preserved
- **Deleted:** Soft delete (recoverable for 30 days)

### Creating a User

1. Navigate to **Admin → Users**
2. Click **+ New User**
3. Fill in:
   - Username (unique, lowercase)
   - Email
   - Full name
   - Password (must pass the password policy)
   - Role
   - Custom fields (optional)
4. Click **Create**

### Importing Users from CSV

1. Navigate to **Admin → Users**
2. Click **Import CSV**
3. Choose a CSV file with the header columns `username`, `email`, `full_name`, `role`, `password`
4. Click **Import users**

Each row is checked on its own. Valid rows create a verified user. A row is skipped when the username or email already exists, the role is not one of `user`, `staff`, `developer`, `admin`, or `cmdb_manager`, the password breaks the password policy, or a required value is missing. The page shows how many users were created and lists each skipped row with its reason. One import accepts up to 500 rows.

### Inviting a User to Set a Password

Click **Send invite** on a user row to email that user a password reset link (valid for 1 hour). The user opens the link, sets a new password, and can then sign in. This needs SMTP configured in Settings; if SMTP is not configured, the page shows a warning and an admin can set the password in Edit user instead.

### Resetting a Forgotten Password

Users can reset their own password without an admin:

1. On the login page, click **Forgot password?**
2. Enter the account email address (or username) and click **Send reset link**
3. Open the link in the email (valid for 1 hour) and set a new password

On success, the old password stops working, all active sessions and API tokens for that user are revoked, and the reset link can not be used again. The request form always shows the same message, so it does not reveal whether an account exists. Email delivery needs SMTP configured in Settings; without it, an admin can still set a password in Admin → Users → Edit user.

### Editing a User

1. Find user in list
2. Click **Edit**
3. Update fields as needed
4. Click **Save**

**Restricted fields:**
- Username: Cannot change (unique identifier)
- Role: Admin-only change
- Password: Requires current password or admin reset

### Deactivating a User

1. Open user detail
2. Click **Deactivate**
3. Confirm

User cannot log in but retains:
- Owned workflows/forms (ownership transfers to admin on deactivation)
- Task history
- Audit trail

### Reactivating a User

1. Find deactivated user (filter by status)
2. Click **Reactivate**
3. User can log in again with original password

---

## Groups

Groups organize users for permission management.

### Built-in Groups

| Group | Purpose |
|-------|---------|
| `admin` | System administrators |
| `developer` | Workflow/form creators |
| `staff` | Reviewers and approvers |
| `user` | End users |

### Custom Groups

Create groups for:
- Department-based access (e.g., "HR Team", "IT Support")
- Project-based access (e.g., "Project Alpha")
- Role combinations (e.g., "Approvers")

**Create:** Admin → Groups → + New Group

### Group Permissions

Groups grant:
- **Workflow access:** Which workflows the group can run
- **Task access:** Which tasks group members can see/claim
- **Form access:** Which forms group members can submit

**Configure:** Edit group → Permissions tab

---

## Authentication

### Local Authentication

Username/password stored in database (hashed with bcrypt).

**Password requirements:**
- Minimum 8 characters
- Mixed case recommended
- Special characters encouraged

**Reset password:** Admin → Users → Reset password (sends email or generates temp password)

### Multi-Factor Authentication (TOTP)

Users can protect their account with a 6-digit code from any TOTP authenticator app
(Google Authenticator, Authy, 1Password, Microsoft Authenticator).

**Set up:**
1. Open the **MFA** button in the header. The modal shows the current status.
2. Click **Set up MFA**. The modal shows a base32 secret key and an `otpauth://` setup link.
3. Add the secret to the authenticator app and enter the current 6-digit code.
4. Click **Enable MFA**. From now on, login asks for a code after the password.

**Login with MFA:** after the password is correct, the server returns a short-lived
MFA challenge token instead of access tokens. The login page asks for the 6-digit code;
`POST /auth/mfa/verify` returns the normal access and refresh tokens. The challenge token
cannot be used as an access token. A code is accepted once; replaying the same code
(or an older one) is rejected.

**Disable MFA:** open **MFA**, enter the account password and a current 6-digit code.
Disabling clears the stored secret.

**Admin notes:** an admin cannot enable MFA for another user (the user must enroll it in
their own account). An admin can switch `mfa_enabled` off for a user, which resets the
secret so the user can enroll again. Accounts with the legacy `mfa_enabled` flag but no
secret are treated as not enrolled at login.

### OIDC Single Sign-On

OIDC single sign-on (Google, Microsoft, Okta, Keycloak and others) is configured
under **Admin → Settings → Single Sign-On (OIDC)**. See
[Single Sign-On with OIDC](./sso-oidc.md) or [Single Sign-On with SAML 2.0](./sso-saml.md).

### LDAP Authentication

If LDAP is configured, users can authenticate with LDAP credentials.

**Flow:**
1. User enters username/password
2. System tries LDAP bind
3. If successful: log in (create local account if new)
4. If fails: fallback to local authentication

**See:** [LDAP Integration](./ldap-integration.md)

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/auth/users` | List users (admin/developer) |
| `POST` | `/auth/register` | Register new user |
| `PUT` | `/auth/users/{id}` | Update user (admin) |
| `DELETE` | `/auth/users/{id}` | Deactivate user (admin) |
| `GET` | `/auth/me` | Get current user profile |
| `PUT` | `/auth/me/password` | Change own password |
| `GET` | `/auth/mfa/status` | Check whether MFA is active for the signed-in user |
| `POST` | `/auth/mfa/setup` | Start TOTP enrollment (returns secret + otpauth URL) |
| `POST` | `/auth/mfa/enable` | Confirm enrollment with a 6-digit code |
| `POST` | `/auth/mfa/disable` | Turn MFA off (password + current code) |
| `POST` | `/auth/mfa/verify` | Complete an MFA login (mfa_token + code → tokens) |

---

## Security Considerations

1. **Strong passwords:** Enforce complexity requirements
2. **Regular audits:** Review active users quarterly
3. **Offboarding:** Deactivate immediately when employees leave
4. **Least privilege:** Assign minimum necessary roles
5. **Audit logging:** All user changes logged
6. **Session management:** Configure timeout in settings

---

## Best Practices

1. **Use groups:** Organize users by function, not just role
2. **Regular reviews:** Audit user access every 3-6 months
3. **Document roles:** Maintain a role permissions matrix
4. **Test before deploy:** Verify permissions in staging first
5. **Backup users:** Export user list before major changes
6. **Monitor logins:** Review login logs for suspicious activity

---

## Related Documentation

- [Single Sign-On with OIDC](./sso-oidc.md)
- [Single Sign-On with SAML 2.0](./sso-saml.md)
- [LDAP Integration](./ldap-integration.md)
- [Table and Field Security](./table-field-security.md)
- [Production Security](../deployment/production.md)

---

*Next: [Scheduler Configuration](./scheduler.md)*
