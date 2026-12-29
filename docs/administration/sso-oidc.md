# Single Sign-On with OIDC

**Version:** 1.0+  
**Last Updated:** 2026-12-29

---

## Overview

The platform supports **OpenID Connect (OIDC)** single sign-on with any standard
identity provider: Microsoft Entra ID (Azure AD), Google Workspace, Okta,
Keycloak, Auth0 and others. OIDC uses the authorization code flow.

- Users sign in from the login page with **Sign in with {provider}**.
- On first login, a local account can be created automatically (auto-provisioning).
- Existing local accounts are matched by email address and bound to the OIDC
  provider subject (`sub`).
- Local password login, LDAP, MFA and SAML 2.0 stay available. SAML 2.0 is
  documented in [Single Sign-On with SAML 2.0](./sso-saml.md); OIDC and SAML can
  be enabled at the same time.

---

## Configuration

Navigate to **Admin → Settings → Single Sign-On (OIDC)**.

| Setting | Description | Required |
|---------|-------------|----------|
| **Enable OIDC single sign-on** | Turns SSO on and shows the login button | Yes |
| **Issuer URL** | Base URL of the identity provider (for example `https://login.microsoftonline.com/<tenant>/v2.0`). The app reads `/.well-known/openid-configuration` from this URL | Yes |
| **Login button label** | Text shown on the login page button (default `Single Sign-On`) | No |
| **Client ID** | OIDC client / application ID | Yes |
| **Client secret** | OIDC client secret. Stored encrypted at rest and never returned by the API. Leave blank on later saves to keep the existing secret | Yes |
| **Scopes** | Space-separated scopes (default `openid email profile`) | No |
| **Allowed email domains** | Comma-separated list (e.g. `example.com,corp.example.com`). Empty allows every domain | No |
| **Callback URL** | Public URL of `/auth/oidc/callback`. Leave empty to derive it from the request URL | No |
| **Frontend URL** | Base URL the browser returns to after SSO (e.g. `https://workflow.example.com`). Empty uses a relative redirect | No |
| **Create local users on first SSO login** | Auto-provisioning toggle | No |
| **Default role for new SSO users** | `user`, `staff`, `developer` or `cmdb_manager` (default `user`). `admin` is not allowed | No |

Register the callback URL in your identity provider as the allowed redirect URI:
`<public backend URL>/auth/oidc/callback` (or the explicit Callback URL you set).

Use **Test Discovery** to check that the issuer URL serves a valid OpenID
configuration. Use **Save OIDC Settings** to persist the configuration. Settings
are stored in `system_settings` and loaded at startup.

---

## Login Flow

1. The login page calls `GET /auth/sso/providers`; when OIDC is configured it
   shows the provider button.
2. The button opens `GET /auth/oidc/login`. The server redirects to the identity
   provider with `state` (a signed, 10-minute JWT that also carries the nonce)
   and a random `nonce`.
3. The identity provider authenticates the user and redirects to
   `GET /auth/oidc/callback?code=...&state=...`.
4. The server validates the state, exchanges the code at the token endpoint,
   fetches the provider JWKS and verifies the ID token: signature, issuer,
   audience (client ID) and nonce.
5. The server finds the local user by bound `sub`, then by email, or creates one
   when auto-provisioning is on and the domain is allowed.
6. The server redirects to `<frontend>/sso-callback?code=<one-time exchange token>`.
   The SPA trades the code at `POST /auth/oidc/exchange` for normal access and
   refresh tokens. The exchange token is valid for 2 minutes and is revoked on
   first use.

Errors are sent back to `/sso-callback?error=...` and shown with a link back to
the login page.

---

## Security Notes

- **ID token verification:** RS256/RS384/RS512, ES256/ES384/ES512 and
  PS256/PS384/PS512 are accepted and checked against the provider JWKS. Issuer,
  audience and nonce are required to match.
- **Purpose-scoped tokens:** `state`, the SSO exchange token, and MFA challenge
  tokens cannot authenticate API requests (they carry a `type` claim).
- **Domain restriction:** set **Allowed email domains** to limit which email
  addresses may sign in.
- **Inactive users** are refused.
- **Client secret** is encrypted at rest (Fernet, keyed from `SECRET_KEY`) and is
  never included in API responses.
- **Auto-provisioned users** get the configured non-admin default role and are
  created as verified.

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/admin/oidc/config` | Get OIDC configuration without the secret (admin) |
| `PUT` | `/admin/oidc/config` | Update OIDC configuration (admin) |
| `POST` | `/admin/oidc/test` | Test discovery for an issuer URL (admin) |
| `GET` | `/auth/sso/providers` | Public list of enabled SSO providers |
| `GET` | `/auth/oidc/login` | Start OIDC login (redirect to the provider) |
| `GET` | `/auth/oidc/callback` | OIDC callback from the provider |
| `POST` | `/auth/oidc/exchange` | Trade the one-time SSO code for tokens |

---

## Related Documentation

- [Single Sign-On with SAML 2.0](./sso-saml.md)
- [User Management](./user-management.md)
- [LDAP Integration](./ldap-integration.md)
- [Table and Field Security](./table-field-security.md)

---

*Next: [LDAP Integration](./ldap-integration.md)*
