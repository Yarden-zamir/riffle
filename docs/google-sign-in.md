# Google Sign-In Spec

## Product Goal

Add Google Sign-In so a reader can identify themselves and optionally sync their shelf, dismissed desk items, and notes across browsers while preserving the current anonymous browser-local experience.

## Current State

- The backend has no authentication layer.
- The frontend is served by FastAPI in production and fetches API data from the same origin.
- Feed/cache data is shared by all users.
- User-specific reading state currently lives only in browser `localStorage` under `changelorg:user-state:v1`.
- Backend `changes` rows still contain legacy `dismissed`, `saved`, and `note` columns, but the web UI treats those fields as compatibility data, not source-of-truth state.

## Goals

- Let users sign in with Google from the frontend.
- Use backend-managed OAuth/OIDC, not Google tokens stored in the browser.
- Store the active login in a secure HTTP-only session cookie.
- Keep anonymous browsing fully functional.
- Allow signed-in users to sync per-change state across browsers.
- Provide a safe one-time import path from existing `localStorage` state into the signed-in account.
- Restrict sign-in to explicitly allowed Google accounts or hosted domains when configured.

## Non-Goals

- Password login.
- Multiple identity providers.
- Admin UI for user management.
- Sharing shelves or notes between users.
- Moving source definitions to per-user subscriptions.
- Making cached feed data private per user.

## Recommended Architecture

Use an OAuth 2.0 Authorization Code flow initiated by the backend.

The frontend should not use Google Identity Services directly for token handling. The browser only follows redirects and later calls `/auth/me` with cookies included automatically.

High-level flow:

1. User clicks `Sign in with Google`.
2. Frontend navigates to `GET /auth/google/start?return_to=<current-path-and-query>`.
3. Backend creates a signed, short-lived OAuth state value and redirects to Google.
4. Google redirects to `GET /auth/google/callback?code=...&state=...`.
5. Backend validates state, exchanges the code for tokens, validates the Google ID token, and upserts the user.
6. Backend creates a server-side session and sets a secure HTTP-only cookie.
7. Backend redirects back to the original `return_to` path.
8. Frontend calls `GET /auth/me` to render signed-in state.

## Data Model

### Users

Add a `users` table.

Fields:

- `id INTEGER PRIMARY KEY AUTOINCREMENT`
- `google_sub TEXT NOT NULL UNIQUE`
- `email TEXT NOT NULL`
- `email_verified INTEGER NOT NULL DEFAULT 0`
- `name TEXT NOT NULL DEFAULT ''`
- `picture_url TEXT NOT NULL DEFAULT ''`
- `hosted_domain TEXT`
- `created_at TEXT NOT NULL`
- `updated_at TEXT NOT NULL`
- `last_login_at TEXT`

Behavior:

- `google_sub` is the stable identity key.
- Email may change and must not be used as the primary identity key.
- Reject sign-in if `email_verified` is false.
- If allow-list configuration is present, reject users whose email or hosted domain is not allowed.

### Sessions

Add a `sessions` table.

Fields:

- `id TEXT PRIMARY KEY`
- `user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`
- `created_at TEXT NOT NULL`
- `expires_at TEXT NOT NULL`
- `last_seen_at TEXT NOT NULL`
- `user_agent TEXT NOT NULL DEFAULT ''`
- `ip_address TEXT NOT NULL DEFAULT ''`

Behavior:

- Session IDs must be generated with cryptographically secure randomness.
- Store only an opaque session ID in the cookie.
- Sessions expire after `CHANGELORG_SESSION_TTL_DAYS`, default `30`.
- Expired sessions are ignored and may be deleted opportunistically.

### User Change State

Add a `user_change_state` table.

Fields:

- `user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`
- `change_key TEXT NOT NULL`
- `dismissed INTEGER NOT NULL DEFAULT 0`
- `saved INTEGER NOT NULL DEFAULT 0`
- `note TEXT NOT NULL DEFAULT ''`
- `created_at TEXT NOT NULL`
- `updated_at TEXT NOT NULL`
- `PRIMARY KEY (user_id, change_key)`

Behavior:

- `change_key` must match the frontend's stable key: `<source_id>:<external_id-or-url-or-title>`.
- Signed-in state lives here, not in the legacy `changes.dismissed`, `changes.saved`, or `changes.note` columns.
- Anonymous state remains in `localStorage`.
- Empty state rows should be deleted instead of retained.

## Configuration

Environment variables:

- `CHANGELORG_AUTH_ENABLED`: Enables auth routes and UI. Default `false` for local/dev safety until configured.
- `CHANGELORG_GOOGLE_CLIENT_ID`: Required when auth is enabled.
- `CHANGELORG_GOOGLE_CLIENT_SECRET`: Required when auth is enabled.
- `CHANGELORG_PUBLIC_BASE_URL`: Public origin, for example `https://changelorg.yarden-zamir.com`.
- `CHANGELORG_SESSION_SECRET`: Required secret for signing OAuth state and any non-session helper cookies.
- `CHANGELORG_SESSION_COOKIE_NAME`: Default `changelorg_session`.
- `CHANGELORG_SESSION_TTL_DAYS`: Default `30`.
- `CHANGELORG_ALLOWED_EMAILS`: Optional comma-separated email allow-list.
- `CHANGELORG_ALLOWED_GOOGLE_DOMAINS`: Optional comma-separated Google hosted-domain allow-list.

Startup behavior:

- If `CHANGELORG_AUTH_ENABLED=true`, fail startup unless the Google client ID, client secret, public base URL, and session secret are configured.
- If auth is disabled, auth routes may return `404` or disabled metadata, but the app must remain usable anonymously.

Google OAuth redirect URI:

- Production: `https://changelorg.yarden-zamir.com/auth/google/callback`
- PR preview: `https://pr.<number>.changelorg.yarden-zamir.com/auth/google/callback` only if previews are intended to support sign-in.
- Local development: `http://127.0.0.1:8000/auth/google/callback` or the configured local API origin.

## API Behavior

### `GET /auth/config`

Returns public auth configuration.

Response:

```json
{
  "enabled": true,
  "provider": "google"
}
```

### `GET /auth/google/start`

Query parameters:

- `return_to`: Optional same-origin path and query to return to after login.

Behavior:

- Validate that `return_to` is a relative path beginning with `/`.
- Reject absolute URLs to prevent open redirects.
- Redirect to Google's authorization endpoint with scopes `openid email profile`.

### `GET /auth/google/callback`

Behavior:

- Validate OAuth state.
- Exchange code for tokens.
- Validate ID token issuer, audience, expiry, subject, and email verification.
- Enforce allow-list configuration.
- Upsert user and create session.
- Set session cookie.
- Redirect to the state-bound `return_to` path.

Failure behavior:

- Clear any partial auth cookies.
- Redirect to `/?auth_error=<safe-code>`.
- Do not expose provider error descriptions directly in the URL.

### `POST /auth/logout`

Behavior:

- Delete the current session if one exists.
- Clear the session cookie.
- Return `204`.

### `GET /auth/me`

Anonymous response:

```json
{
  "authenticated": false,
  "user": null
}
```

Authenticated response:

```json
{
  "authenticated": true,
  "user": {
    "id": 1,
    "email": "user@example.com",
    "name": "User Name",
    "picture_url": "https://..."
  }
}
```

### `GET /me/change-state`

Requires authentication.

Response:

```json
{
  "state": {
    "1:release-123": {
      "dismissed": true,
      "saved": false,
      "note": ""
    }
  }
}
```

### `PUT /me/change-state/{change_key}`

Requires authentication.

Request:

```json
{
  "dismissed": true,
  "saved": false,
  "note": "Optional note"
}
```

Behavior:

- Validate `change_key` length and shape.
- Trim notes only when checking whether the row is empty; preserve user-entered note text otherwise.
- Upsert non-empty state.
- Delete the row when all values are empty/default.
- Return the normalized state for the key.

### `POST /me/change-state/import`

Requires authentication.

Request:

```json
{
  "state": {
    "1:release-123": {
      "dismissed": true,
      "saved": true,
      "note": "Read later"
    }
  },
  "conflict_strategy": "keep_server"
}
```

Conflict strategies:

- `keep_server`: Existing signed-in state wins. Recommended default.
- `overwrite_server`: Imported browser state wins.
- `merge`: Booleans are ORed and non-empty imported notes are appended after existing notes with a blank line separator.

Behavior:

- Enforce a maximum number of imported keys, for example `5000`.
- Enforce the existing note length limit of `10000` characters.
- Return import counts: `created`, `updated`, `skipped`.

## Frontend Behavior

### Anonymous Mode

- Current behavior remains the default when auth is disabled or the user is signed out.
- Desk dismissal, shelf state, and notes continue using `localStorage`.
- No auth UI should block reading the public feed.

### Signed-In Mode

- On app start, call `/auth/config` and `/auth/me`.
- If authenticated, load `/me/change-state` and use it as the source of truth for shelf, dismissed, and note state.
- Persist signed-in state changes through `PUT /me/change-state/{change_key}`.
- Avoid writing signed-in changes back to anonymous `localStorage`.
- If a save fails, keep the optimistic UI change visible but show a non-blocking sync error and retry on the next edit or reload.

### Import Prompt

After first successful sign-in in a browser:

- If `localStorage` has non-empty anonymous state, show a prompt: `Import this browser's shelf and notes into your account?`
- Recommended primary action: `Import` using `keep_server`.
- Secondary action: `Not now`.
- Store a local marker after the user chooses, for example `changelorg:auth-import-dismissed:v1:<user-id>`.
- Do not clear anonymous `localStorage` automatically.

### UI Elements

- Header/account area shows `Sign in with Google` when signed out.
- Signed-in state shows avatar or initials, email/name, and `Sign out`.
- Auth errors from `auth_error` query param should be translated to safe user-facing messages.
- Keep URL query parameters for feed selection unchanged.

## Security Requirements

- Never store Google access tokens, refresh tokens, or ID tokens in `localStorage`.
- Prefer not to persist Google tokens at all after ID token validation; store only user profile fields and the local session.
- Use `HttpOnly`, `Secure`, and `SameSite=Lax` on the session cookie in production.
- Use `SameSite=Lax` so the OAuth callback can set/read cookies safely after cross-site redirects.
- Protect state-changing authenticated endpoints from CSRF.
- Accept `Origin`/`Referer` only from `CHANGELORG_PUBLIC_BASE_URL` for cookie-authenticated mutation requests.
- Session lookup must fail closed when the cookie is missing, unknown, expired, or malformed.
- Do not log OAuth codes, tokens, raw ID tokens, or session IDs.
- Use constant-time comparison for signed state values where applicable.
- Prevent open redirects by only accepting relative `return_to` values.

## Deployment Notes

- Store Google client secret and session secret as deployment secrets, not committed config.
- The production Google OAuth client must include the production callback URL.
- If PR previews need sign-in, each preview callback URL must be supported by the OAuth client. If that is not practical, keep auth disabled for PR environments.
- Existing anonymous users should see no behavior change until they choose to sign in.

## Testing Plan

Backend tests:

- Auth disabled returns safe config and does not require OAuth env vars.
- Auth enabled fails startup when required config is missing.
- `return_to` rejects absolute URLs and protocol-relative URLs.
- Callback rejects invalid state.
- Callback rejects unverified email.
- Callback enforces allowed emails and hosted domains.
- Session cookie authenticates `/auth/me`.
- Expired session is treated as anonymous.
- Logout deletes session and clears cookie.
- User change-state CRUD creates, updates, and deletes rows correctly.
- Import endpoint enforces limits and conflict strategies.

Frontend tests/manual checks:

- Signed-out app remains usable and local shelf/notes still work.
- Sign-in redirects back to the same feed URL query state.
- Signed-in shelf/notes survive a second browser session.
- Anonymous local state import does not duplicate entries.
- Logout returns to anonymous mode without deleting local anonymous state.

## Rollout Plan

1. Add database tables and store helpers behind tests.
2. Add auth config parsing and disabled-mode behavior.
3. Add backend OAuth/session routes.
4. Add user change-state endpoints.
5. Add frontend account UI and signed-in state loading.
6. Add local-state import prompt.
7. Configure Google OAuth credentials in production.
8. Enable `CHANGELORG_AUTH_ENABLED=true` in production after callback verification.

## Open Questions

- Should production sign-in be restricted to specific emails, a Google Workspace hosted domain, or open to any Google account?
- Should PR previews support sign-in, or should auth stay disabled outside production?
- Should signed-in users eventually get private source subscriptions, or should sources remain globally shared?
- Should account deletion be supported in the first auth release?
