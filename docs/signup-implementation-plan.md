# Sign-Up / User Registration — Implementation Plan and Record

> Status: **implemented**. Backend and frontend suites are green.
> See "What was implemented" below for the as-built detail.

---

## 1. Existing architecture discovered

**Backend** — FastAPI 0.115 + Pydantic v2 + SQLAlchemy 2.0 + Alembic, Python 3.12.
Development and tests use SQLite; production uses PostgreSQL.

| Concern | Where |
|---|---|
| App factory, router mounting under `OPENCE_API_PREFIX` (`/api/v1`) | `backend/app/main.py` |
| Settings (`OPENCE_*` env, `.env` discovery) | `backend/app/core/config.py` |
| Structured errors `{"error":{code,message,details}}` | `backend/app/core/errors.py` |
| In-process sliding-window rate limiter | `backend/app/core/rate_limit.py` |
| bcrypt (cost 12) + HS256 session JWT | `backend/app/core/security.py` |
| User model | `backend/app/users/models.py` |
| Auth endpoints | `backend/app/auth/router.py` |
| Auth service / request dependencies | `backend/app/auth/service.py` |
| Migrations (linear chain) | `backend/migrations/versions/` |
| External-service seam (`get_grader`, `get_notebook_backend`) | `backend/app/integrations/` |

Sessions are **stateless**: a signed JWT in the `opencs_session` HttpOnly,
`SameSite=lax` cookie. There is no session table and no refresh token.
`hub_username` is the canonical JupyterHub identity and is always generated
server-side.

**Frontend** — React 18 + Vite 6 + react-router-dom 6, Vitest + Testing Library.
No UI library: global CSS classes (`.card`, `.stack`, `.field`, `.input`,
`.btn`, `.notice-*`, `.spinner`) over design tokens in
`frontend/src/styles/app.css`.

| Concern | Where |
|---|---|
| Route table, `Protected` guard | `frontend/src/app/routes.tsx` |
| Session state (`user`, `signIn`, `signOut`, `refresh`, `mode`) | `frontend/src/app/AuthContext.tsx` |
| Typed fetch wrapper, `ApiError`, `onUnauthorized` | `frontend/src/api/client.ts` |
| Types mirroring the API | `frontend/src/api/types.ts` |
| Existing auth page | `frontend/src/features/auth/Login.tsx` |

## 2. Starting point

Registration already existed as uncommitted work: a `POST /auth/register`
endpoint, `RegisterRequest` + password policy, `create_account()`, a
`Signup.tsx` page, the `/signup` route, a `terms_accepted_at` column and
migration `e5f6a7b8c9d0`, plus 18 backend and 9 frontend tests. The remaining
work was production enablement, email verification, defects and documentation.

## 3. Design decisions

| Decision | Choice | Rationale |
|---|---|---|
| Production self-registration | Explicit opt-in `OPENCE_SELF_REGISTRATION_IN_PRODUCTION` (default **false**) | Password accounts on a deployed system are a deliberate, auditable act. Default posture stays OIDC-first. |
| Email verification | Opt-in `OPENCE_EMAIL_VERIFICATION_REQUIRED`, **forced on** by the production opt-in | Prevents unverified addresses creating accounts in a live deployment. |
| Consent | Terms accepted at signup, audited in `terms_accepted_at`; checkbox text stays plain (no hosted legal pages) | No invented legal copy; the audit trail is what matters. |
| Auth shell | Shared `AuthShell` component | Removes ~28 duplicated lines between login and signup and makes mobile behaviour identical. |
| Verification tokens | 256-bit `secrets`, stored as sha256, single-use, TTL'd, rotated on resend | A database read cannot be replayed as a working link. |

## 4. What was implemented

### Backend

**`POST /api/v1/auth/register`** (existing, extended) — 201. Validates,
rejects duplicate emails with `409 EMAIL_TAKEN`, hashes with bcrypt, assigns
`role`/`hub_username`/`is_active` server-side, and stamps `terms_accepted_at`.
When verification is required the response has `verification_required: true`
and **no session cookie**; otherwise it sets the cookie (unchanged behaviour).

**`POST /api/v1/auth/verify-email`** (new) — `{token}` → `200` with
`{user, expires_in}` and a session cookie. Unknown, expired and already-used
tokens all return `400 INVALID_VERIFICATION_TOKEN` with one identical message,
so a token cannot be probed.

**`POST /api/v1/auth/resend-verification`** (new) — `{email}` → always
`{"ok": true}` and rate limited (3/min). Never reveals whether the address
exists, so it cannot enumerate accounts.

**`GET /api/v1/auth/mode`** (extended) — now
`{mode, registration, verification_required}`.

**`POST /api/v1/auth/login`** — returns `403 EMAIL_NOT_VERIFIED` when the
account is unverified and verification is required. Disclosing this is safe
because the caller already proved the password.

Order of checks in `register` is unchanged: Pydantic → `registration_open()` →
rate limit → `create_account`.

**Service** (`backend/app/auth/service.py`)
- `issue_email_verification()` — invalidates outstanding tokens, mints a new
  one, stores the digest, emails the link.
- `consume_email_verification()` — marks the token used and the account
  verified, returns the user.
- `create_account()` — verification branch; if the mail cannot be sent the
  account row is **deleted** and the API returns `503 UPSTREAM_UNAVAILABLE`,
  so nobody is stranded in an unverifiable state. The `IntegrityError`
  fallback now distinguishes a duplicate email from a `hub_username` collision
  instead of reporting every unique violation as `EMAIL_TAKEN`.
- `authenticate_dev()` — refuses unverified accounts when verification is on.

**Mail** (`backend/app/integrations/mail.py`, new) — `Mailer` protocol with
`SmtpMailer` (stdlib `smtplib` + STARTTLS), and `NullMailer` when no SMTP host
is configured. Exposed as the `get_mailer` FastAPI dependency so tests override
it, matching the existing grader/notebook seam. The SMTP password and the raw
token are never logged.

**Runtime guard** (`Settings.validate_runtime`) — production still refuses
`auth_mode=dev` unless `OPENCE_SELF_REGISTRATION_IN_PRODUCTION=true`, and that
opt-in additionally requires `OPENCE_REGISTRATION_ENABLED=true`,
`OPENCE_EMAIL_VERIFICATION_REQUIRED=true`, a non-empty `OPENCE_SMTP_HOST`, and
`auth_mode=dev` (self-service registration only mints password accounts).
Every pre-existing production check is unchanged.

`registration_open()` applies the same `auth_mode == "dev"` condition, so
`/auth/mode` never advertises a sign-up form whose submit would then be
refused with `403`.

### Database

Migration **`a7b8c9d0e1f2_email_verification`** (revises `e5f6a7b8c9d0`),
additive only and rolling-deploy safe:
- `users.email_verified_at` — `timestamptz NULL`.
- `email_verifications` — `id`, `user_id` (FK → `users.id`, `ON DELETE
  CASCADE`), `token_hash` (unique), `expires_at`, `consumed_at`,
  `created_at`, `updated_at`.
- Backfill: `UPDATE users SET email_verified_at = created_at WHERE
  password_hash IS NOT NULL`, so seeded demo accounts and anyone who registered
  before this change keep working.

`is_active` remains the admin-disable switch; verification is a separate
column so the two concerns never collide.

### Frontend

- **`Signup.tsx`** — full name, email, password, confirm password, optional
  class code, terms checkbox; inline validation with `aria-invalid` and
  `aria-describedby`; password visibility toggle; 4-segment strength meter;
  spinner + double-submit guard; `EMAIL_TAKEN` shown inline on the email field.
  On `verification_required` it swaps to a "Check your email" panel with a
  resend button instead of navigating.
- **`VerifyEmail.tsx`** (new) — `/verify-email?token=…`. POSTs once (guarded
  against StrictMode double-invoke, important because tokens are single-use),
  then confirms and continues, or offers a "send a new link" form.
- **`Login.tsx`** — shared `AuthShell`, password toggle, and an
  `EMAIL_NOT_VERIFIED` warning with a resend action.
- **`AuthShell.tsx`** (new) — shared brand lockup and gradient background.
- **`ClassesPage.tsx`** — consumes the `joinWarning` navigation state that
  registration sets when the optional class code fails, so the failure is no
  longer silently dropped.
- **`AppRoutes`** — public `/verify-email` route.
- **CSS** — `.auth-shell` (+ mobile rules), `.input[aria-invalid="true"]` red
  border and focus ring, disabled-input styling.

### Fixes to the pre-existing signup work

| Issue | Fix |
|---|---|
| "Use at most 72 characters." for a 72-**byte** check | Message now says bytes |
| `a1` scored "Too short" only at score 0, so short-but-complex read "Weak"/"Good" | Score is 0 below the 8-char minimum; the bar never overstates |
| `notice-success` set immediately before `navigate()`, never visible | Removed |
| `joinWarning` navigation state never consumed | `ClassesPage` renders it |
| `RegisterRequest` docstring listed the server-decided fields as if they were the payload | Rewritten |
| Any `IntegrityError` reported as `EMAIL_TAKEN` | Duplicate email and hub-username collision are distinguished |
| Auth shell duplicated across login and signup | Extracted to `AuthShell` |

## 5. Files

**Created**
- `backend/app/integrations/mail.py`
- `backend/migrations/versions/a7b8c9d0e1f2_email_verification.py`
- `backend/tests/test_email_verification.py`
- `frontend/src/components/AuthShell.tsx`
- `frontend/src/features/auth/VerifyEmail.tsx`
- `frontend/src/test/verify-email.test.tsx`
- `docs/signup-implementation-plan.md` (this document)

**Modified**
- `backend/app/core/config.py` — production opt-in, verification + SMTP
  settings, resend rate limit, extended `validate_runtime`.
- `backend/app/auth/{router,schemas,service}.py`
- `backend/app/users/models.py`, `backend/app/db/registry.py`
- `backend/tests/{conftest,fakes,test_register,test_migrations}.py`
- `frontend/src/{api/client.ts,api/types.ts,app/AuthContext.tsx,app/routes.tsx}`
- `frontend/src/features/auth/{Signup,Login}.tsx`
- `frontend/src/features/classes/ClassesPage.tsx`
- `frontend/src/styles/app.css`
- `frontend/src/test/signup.test.tsx`
- `docs/API.md`, `.env.example`, `docs/deployment/NETWORK_AND_SECURITY.md`,
  `frontend/README.md`

**Removed:** none.

**Dependencies added:** none.

## 6. Security notes

- Passwords: bcrypt cost 12, 72-byte cap, never stored or returned in plaintext;
  `password_hash` is absent from every response schema.
- Mass assignment: `RegisterRequest` has exactly four client-settable fields.
  `role`, `hub_username`, `is_active`, `password_hash` and the verification
  timestamps are server-decided (covered by
  `test_privilege_fields_are_not_client_settable`).
- Verification tokens: 256-bit, stored hashed, single-use, TTL'd, rotated on
  resend, uniform failure message.
- No account enumeration on resend.
- Rate limits: register 5/min, resend 3/min (per process and per IP — see
  limitations).
- Secrets come only from `OPENCE_*` environment variables.
- CSRF posture is unchanged (`SameSite=lax`, HttpOnly cookie).

## 7. Tests

**Backend** — `cd backend && .venv/bin/pytest -q`: **238 passed**.

New coverage in `backend/tests/test_email_verification.py`:
unverified registration grants no session and stores only the token digest;
unverified login is refused; verify signs the user in and the link cannot be
reused; expired token rejected; unknown and used tokens share one message;
resend rotates and invalidates; resend does not reveal account existence;
resend is rate limited; a mail failure rolls the account back; verification off
still grants a session; pre-existing verified accounts still sign in.

In `backend/tests/test_register.py`: production opt-in opens registration,
production default still refuses, OIDC never advertises registration, and four
`validate_runtime` cases (dev auth blocked by default, opt-in demands
verification + SMTP, opt-in rejected alongside an OIDC provider, a fully
configured opt-in passes every check).

In `backend/tests/test_migrations.py`: the new column and table exist after
`upgrade head`, existing password accounts are backfilled as verified, and the
chain still downgrades cleanly.

**Frontend** — `cd frontend && npx tsc --noEmit && npm run test -- --run`:
**36 passed** across 7 files. New coverage in
`frontend/src/test/verify-email.test.tsx` (6) and additional
`src/test/signup.test.tsx` cases: the check-your-email panel replaces
navigation, resend from the pending panel, the emailed link confirms and
continues, a rejected token offers a new link, a linkless `/verify-email` makes
no API call, `EMAIL_NOT_VERIFIED` on login offers a resend, the strength label
never overstates a short password, and the registration-disabled banner
disables submit.

**Scenarios from the brief, all verified**
successful registration · invalid email · existing email · weak password ·
password mismatch · empty required fields · backend/API failure · rapid double
submit · responsive layout · login navigation from signup. An unverified
double submit is additionally prevented by an `if (submitting) return` guard
and the disabled submit button.

## 8. Running and testing the flow

```bash
cd backend
.venv/bin/alembic upgrade head          # applies a7b8c9d0e1f2
.venv/bin/python ../scripts/seed.py     # demo accounts
.venv/bin/uvicorn app.main:app --reload --port 8000

cd frontend
npm run dev                             # http://localhost:5173
```

Open <http://localhost:5173/signup>. With verification off (the development
default) you are signed in and redirected straight away. To exercise the
verification flow locally:

```bash
OPENCE_EMAIL_VERIFICATION_REQUIRED=true    # in backend/.env
```

With no `OPENCE_SMTP_HOST` set, `NullMailer` logs that it dropped the message
and the link is not delivered. To see it, provide SMTP settings, or read the
token from the `email_verifications` row's digest — practical only with a real
relay such as MailHog on `OPENCE_SMTP_HOST=localhost:1025`.

Checks:

```bash
cd backend  && .venv/bin/pytest -q
cd frontend && npx tsc --noEmit && npm run test -- --run && npm run build
```

## 9. Remaining limitations

- **OIDC login is not implemented.** `auth_mode=oidc` refuses password auth and
  has no authorize/callback flow. This predates the work here and is unchanged.
- **Terms and Privacy have no hosted pages.** The checkbox states consent and
  the server audits it via `terms_accepted_at`; there is no legal text to link.
- **Rate limiting is per process and per IP.** It does not span replicas and
  shares one bucket behind a proxy that does not rewrite `X-Forwarded-For`.
- **No password reset or change-password flow.** A registered user can only use
  the password chosen at signup.
- **Verification needs an operator-supplied SMTP relay.** Development falls back
  to `NullMailer`, which discards the message.
- **`email_verified_at` is not exposed by the API.** `UserOut` omits it, so the
  consent/verification audit trail is readable only from the database.
