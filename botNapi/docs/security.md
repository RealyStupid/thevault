# `core/security.py` — Passwords and bearer authentication

This module provides password hashing and verification, access-token signing,
current-user lookup, and administrator authorization. Current HTTP routes are
in `api/router/auth.py`, `api/router/users.py`, `api/router/accounts.py`, and
`api/router/crypto.py`.

## Import-time objects

- `pwd_context` is created from `PasswordHash.recommended()`.
- `oauth2_scheme` is an `OAuth2PasswordBearer` configured with
  `tokenUrl="/api/auth/token"`, matching the login route.
- Settings are obtained from `get_config()` when token helpers run rather than
  being captured in a module-level settings variable.

The bearer dependency extracts the Authorization header. Missing or malformed
bearer credentials are rejected by FastAPI's OAuth2 dependency.

## `hash_password(password)`

Passes the plaintext password to `pwd_context.hash()` and returns the encoded
hash for storage in `Users.password_hashed`.

- Store only the hash; never return or log the plaintext password.
- Signup request validation currently requires 12–128 characters.
- The helper itself does not enforce that policy.
- The exact password-hashing algorithm is selected by installed `pwdlib`.
- Do not replace password hashing with a fast general-purpose digest.

## `verify_password(plain_password, hashed_password)`

Delegates verification to the same `pwd_context` and returns its boolean result.
The login route queries a user by normalized email and uses this helper to
compare credentials. It does not retrieve the user or create tokens itself.
Unexpected hasher exceptions propagate; they are not silently treated as a
valid login.

## `create_access_token(data, expires_delta=None)`

1. Copies the input `dict[str, str]`.
2. Uses `expires_delta` when truthy, otherwise
   `ACCESS_TOKEN_EXPIRE_MINUTES`.
3. Adds or replaces the `exp` claim using UTC time.
4. Signs the claims with the configured `SECRET_KEY` and `ALGORITHM`.

The login route sets `sub` to the normalized user's email. This helper does not
add a subject, issuer, audience, role, issued-at claim, refresh token, or
revocation record on its own. A zero `timedelta` is falsey and therefore uses
the configured default lifetime.

Production configuration rejects the built-in JWT secret and requires at least
32 characters. This length check does not generate or store a secret for the
operator; use a high-entropy secret from a deployment secret store.

## `get_current_user(token, db)`

This FastAPI dependency:

1. Decodes the token with the configured secret and only the configured
   algorithm.
2. Reads and runtime-checks the `sub` claim as a string email.
3. Queries `Users.email` through the request's `AsyncSession`.
4. Returns the ORM `Users` object or raises `401 Unauthorized`.

The 401 response is generic and includes `WWW-Authenticate: Bearer`. JWT decode
errors are translated to that response. Database errors are not caught and
propagate through the route/session machinery.

The token's identity is email-based, not user-ID-based. Changing a user's email
can prevent existing tokens from resolving. The dependency verifies the user
row still exists but does not check account status, token revocation, or
permissions.

## `get_current_admin(current_user)`

Depends on `get_current_user` and requires `current_user.role == RoleEnum.ADMIN`.
Non-admin users receive `403 Forbidden`. The administrator-only `POST
/api/users` route uses this dependency. Public signup does not accept a role,
so clients cannot assign themselves admin status.

The current project does not define a bootstrap-admin API. Provision the first
admin through an explicitly controlled operational/database process.

## Authentication routes and data flow

```text
POST /api/auth/register
  -> validate UserRegister
  -> reject duplicate handle/email
  -> hash_password
  -> insert Users(role=USER)

POST /api/auth/token
  -> find user by normalized email
  -> verify_password
  -> create_access_token(sub=user.email)

protected route
  -> OAuth2 bearer extraction
  -> get_current_user
  -> optional get_current_admin
```

Tokens are ordinary bearer credentials. Use HTTPS for clients, protect
`SECRET_KEY`, and avoid logging Authorization headers or tokens. This module
does not implement refresh tokens, logout/revocation, MFA, rate limiting,
password reset, or session/device tracking.

See [config.md](./config.md) for auth settings and
[database.md](./database.md) for request-session behavior.
