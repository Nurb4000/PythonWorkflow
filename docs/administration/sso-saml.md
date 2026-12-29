# Single Sign-On with SAML 2.0

**Version:** 1.0+  
**Last Updated:** 2026-12-29

---

## Overview

The platform supports **SAML 2.0** single sign-on (SP-initiated, HTTP-Redirect
AuthnRequest, HTTP-POST Response) with standard identity providers such as
Microsoft Entra ID (Azure AD), Okta, Keycloak, ADFS and Shibboleth.

- Users sign in from the login page with **Sign in with {provider}**.
- On first login, a local account can be created automatically (auto-provisioning).
- Existing local accounts are matched by the SAML NameID (bound on first login)
  or by email address; the NameID is stored in `users.saml_subject`.
- Local password login, LDAP, MFA and OIDC stay available. OIDC is documented in
  [Single Sign-On with OIDC](./sso-oidc.md); both providers can be enabled at the
  same time and appear as separate login buttons.

---

## Configuration

Navigate to **Admin → Settings → Single Sign-On (SAML)**.

| Setting | Description | Required |
|---------|-------------|----------|
| **Enable SAML single sign-on** | Turns SAML on and shows the login button | Yes |
| **IdP Entity ID** | The identity provider's Entity ID / Issuer (for example `https://idp.example.com`) | Yes |
| **IdP SSO URL** | The identity provider's SSO endpoint (HTTP-Redirect binding) | Yes |
| **IdP X.509 certificate** | The identity provider's signing certificate (PEM). Stored in `system_settings`, never returned by the API. Leave blank on later saves to keep the existing certificate | Yes |
| **SP Entity ID** | Our Service Provider Entity ID. Empty uses `instant-workflow` | No |
| **ACS URL** | Public URL of `/auth/saml/acs`. Empty derives it from the request URL | No |
| **Frontend URL** | Base URL the browser returns to after SSO. Empty falls back to the OIDC Frontend URL or a relative redirect | No |
| **Login button label** | Text shown on the login page button (default `Single Sign-On (SAML)`) | No |
| **Allowed email domains** | Comma-separated list (e.g. `example.com,corp.example.com`). Empty allows every domain | No |
| **Create local users on first SSO login** | Auto-provisioning toggle | No |
| **Default role for new SSO users** | `user`, `staff`, `developer` or `cmdb_manager` (default `user`). `admin` is not allowed | No |

At the identity provider, configure:

- **ACS URL / Reply URL:** `<public backend URL>/auth/saml/acs` (or the explicit ACS URL you set).
- **SP Entity ID / Audience:** the SP Entity ID shown in Settings (`instant-workflow` by default).
- **NameID:** the user's unique identifier at the IdP (for example email or an
  immutable user ID).
- **Attributes (optional):** email (`email`, `mail`), display name
  (`displayName`, `name`), first/last name (`firstName`/`lastName`), username
  (`username`, `uid`). If no email attribute is sent, an email-shaped NameID is
  used as the email address.

Use **Test Certificate** to check that a valid IdP certificate is stored. Use
**Save SAML Settings** to persist the configuration. Settings are stored in
`system_settings` and loaded at startup.

---

## Login Flow

1. The login page calls `GET /auth/sso/providers`; when SAML is configured it
   shows the SAML provider button.
2. The button opens `GET /auth/saml/login`. The server redirects to the IdP SSO
   URL with a deflated `AuthnRequest` (`SAMLRequest`) and a signed, 10-minute
   `RelayState` that carries the request ID and a random nonce.
3. The identity provider authenticates the user and POSTs a `SAMLResponse` and
   the `RelayState` back to `POST /auth/saml/acs`.
4. The server validates the RelayState (signature, expiry, one-time use),
   verifies the XML signature on the SAML Response or Assertion with the stored
   IdP certificate (`signxml`), and checks the Conditions (NotBefore /
   NotOnOrAfter with 120 s clock skew, Audience = SP Entity ID),
   SubjectConfirmationData (Recipient, expiry, InResponseTo) and Issuer.
5. The server finds the local user by bound `saml_subject`, then by email, or
   creates one when auto-provisioning is on and the domain is allowed.
6. The server redirects to `<frontend>/sso-callback?code=<one-time exchange token>`.
   The SPA trades the code at `POST /auth/oidc/exchange` (shared SSO exchange
   endpoint) for normal access and refresh tokens. The exchange token is valid
   for 2 minutes and is revoked on first use.

Errors are sent back to `/sso-callback?error=...` and shown with a link back to
the login page.

---

## Security Notes

- **XML signature verification:** the Response signature or the Assertion
  signature is verified against the configured IdP X.509 certificate using
  `signxml`. Unsigned, tampered or wrong-key responses are rejected. Only the
  XML nodes returned by the verifier are trusted (protects against signature
  wrapping). SHA-1 signature and digest methods are rejected.
- **Purpose-scoped tokens:** `RelayState`, the SSO exchange token, and MFA
  challenge tokens cannot authenticate API requests (they carry a `type` claim).
  The RelayState is revoked after one successful login.
- **Domain restriction:** set **Allowed email domains** to limit which email
  addresses may sign in.
- **Inactive users** are refused.
- **IdP certificate** is never included in API responses.
- **Auto-provisioned users** get the configured non-admin default role and are
  created as verified.

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/admin/saml/config` | Get SAML configuration without the certificate (admin) |
| `PUT` | `/admin/saml/config` | Update SAML configuration (admin) |
| `POST` | `/admin/saml/test` | Check that a usable IdP certificate is stored (admin) |
| `GET` | `/auth/sso/providers` | Public list of enabled SSO providers (OIDC and/or SAML) |
| `GET` | `/auth/saml/login` | Start SAML login (redirect to the IdP SSO URL) |
| `POST` | `/auth/saml/acs` | Assertion Consumer Service (SAML Response POST from the IdP) |
| `POST` | `/auth/oidc/exchange` | Trade the one-time SSO code for tokens (shared by OIDC and SAML) |

---

## Related Documentation

- [Single Sign-On with OIDC](./sso-oidc.md)
- [User Management](./user-management.md)
- [LDAP Integration](./ldap-integration.md)
- [Table and Field Security](./table-field-security.md)

---

*Next: [LDAP Integration](./ldap-integration.md)*
