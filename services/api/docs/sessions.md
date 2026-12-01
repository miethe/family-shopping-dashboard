---
title: Native client sessions
---

# Native client sessions

Send `"client":"ios"` in the JSON body of `POST /api/v1/auth/login` or
`POST /api/v1/auth/register`, alongside email and password:

```json
{"email":"rowan@example.invalid","password":"InventedPass123!","client":"ios"}
```

The response includes the existing user fields, a nested `token` containing
`access_token`, `token_type:"bearer"`, `expires_in:86400`, plus top-level
`refresh_token` and `refresh_expires_in` (initially 2592000 seconds). Mobile
registration also returns that nested access token. The account and the first
session are committed together. If issuance fails, registration rolls back and
the same email can be retried. Without opt-in, registration and login retain
their original response keys and 24-hour access tokens. Registration remains open.

All paths below start with `/api/v1/auth`:

| POST path | Request | Success |
|---|---|---|
| `/refresh` | Legacy web access JWT in the Authorization header | 200, legacy token response with a fresh 24-hour JWT |
| `/session/refresh` | JSON `{"refresh_token":"<opaque credential>"}`; no bearer | 200: `{"access_token":"<JWT>","token_type":"bearer","expires_in":86400,"refresh_token":"<successor>","refresh_expires_in":2592000}` |
| `/session/revoke` | Same JSON; no bearer | 204, empty body; unknown, malformed and already revoked credentials also return 204 |
| `/sessions/revoke-all` | `Authorization: Bearer <access JWT>`; no body | 204, empty body; revokes every refresh family for that user |

Refresh failures, including malformed input, return 401 with
`{"detail":"Invalid session"}`. Revoke-all uses the same 401 for missing/invalid
bearers or a deleted user. Session issuance/refresh responses have `Cache-Control:
no-store`. Never put credentials in URLs. Store credentials in Keychain, serialize
refresh requests, and atomically replace the stored credential pair after success.
Retry a lost refresh response with the previous refresh token within 30 seconds.
Only the immediately previous token qualifies: it returns the **same** access JWT,
successor and lifetimes, without moving either deadline. Its successor must still
be live and unused. Older/out-of-window reuse revokes the whole family; sign in
again after 401. Sign-out revokes the entire supplied token's family. Native
access JWTs have a signed `native_session` claim. They remain usable on protected
routes until expiry, including after sign-out. The legacy bearer refresh endpoint
returns 401 for any JWT carrying that claim, including after family expiry.

Enable native issuance only when all workers enforce the native renewal rule.

Each refresh extends idle expiry by 30 days, capped at 180 days from family
creation; `refresh_expires_in` shortens near that cap. Optional settings default to
`AUTH_SESSION_IDLE_DAYS=30`, `AUTH_SESSION_MAX_DAYS=180`, and
`AUTH_SESSION_GRACE_SECONDS=30`; no environment changes are required.

Only SHA-256 token hashes are persisted. Initial credentials use 32 OS CSPRNG
bytes. Rotation uses a 256-bit HMAC-SHA-256 pseudorandom stream seeded by that
credential, with a domain-separated key derived from the existing JWT secret.
This deliberate design permits identical retry recovery across workers/restarts
without plaintext, encrypted credentials or a process cache. Recovery requires
both the predecessor and server key. Key changes can invalidate in-flight retries.
Release requires an owner decision on this construction and an isolated rehearsal
of key agreement across workers and rollover. See [rotation guidance in RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html#section-4.14).

A no-op user-row UPDATE (preserving `id` and `updated_at`) acquires the transaction
lock before session reads: PostgreSQL row lock, SQLite writer lock. Issuance,
rotation and both revocation operations share it. Opportunistic cleanup on native
login/issuance and refresh deletes rows expired over 30 days ago, retaining one
oldest anchor per still-retained family to preserve its absolute deadline. Pruned
tokens become unknown; retained-anchor replay still revokes its family. There is
no scheduler, account-active field or password-change endpoint in this API.

Application logging does not record request bodies or headers. Legacy WebSocket
query strings are redacted; ASGI trace body dumps and database driver DEBUG dumps
are suppressed, SQL echo is disabled and bind parameters are hidden. External
proxy logging was not inspected. Migration `b91_auth_sessions` only creates the
new table/indexes; downgrade drops that table. Production PostgreSQL rehearsal
on a separate database copy and independent review remain release requirements.

Run the single-process API suite from `services/api` after `uv sync --extra dev`:

```bash
mkdir -p .leg-artifacts/tests/tmp
TMPDIR="$PWD/.leg-artifacts/tests/tmp" \
UPLOAD_DIR="$PWD/.leg-artifacts/tests/uploads" \
DATABASE_URL='sqlite+aiosqlite:///:memory:' PYTHONPATH="$PWD" \
.venv/bin/pytest -q --basetemp="$PWD/.leg-artifacts/tests/pytest"
```

`tests/integration/test_auth_sessions.py` covers lifecycle, privacy and forced
overlap on independent connections. `test_auth_sessions_migration.py` exercises
real Alembic upgrade/downgrade/upgrade against a disposable populated SQLite
parent schema with foreign keys enabled, plus PostgreSQL DDL compilation. These
are not a substitute for the separate production database-copy rehearsal.
