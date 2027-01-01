# Deployment

## Deployment mode

`HV_DEPLOYMENT_MODE` accepts exactly `selfhost` (default) or `hosted`. Invalid values
stop the process at configuration initialization with the allowed values in the error.
Set it in the backend process environment; a custom container deployment must pass it
explicitly to the container. Changing it requires restarting the backend.

Both modes use the same image, authentication and organization isolation. `selfhost`
offers token-gated first-run setup on an empty database. `hosted` suppresses setup:
`GET /api/setup` reports `required: false`, every non-GET request returns the closed
setup 404, and `/setup` redirects to login. Hosted mode offers public signup with
email confirmation and enforces the quotas described below; legal pages remain deferred. Password recovery is available
in both modes when mail is configured. Login uses the
selected rate-limit profile described below. The
[policy table](docs/architecture.md#deployment-modes) records only decisions with
implemented readers. Opt-in error tracking is configured separately below.

The portable installer below is selfhost-only and unchanged, including `start`'s
setup-token flow. Its manifest relies on the `selfhost` default; it does not forward
`HV_DEPLOYMENT_MODE` from the caller or accept it in `.env.selfhost`. Its HTTP/HTTPS
`VERWALINO_MODE` is a separate transport choice. Use a separately managed deployment
to run hosted mode; do not use the portable installer to start a hosted service.
The managed server's [production app opt-in](#production-app-mode-and-mail-opt-in)
provides that separate deployment path while retaining the portable base manifest.

For the retained `docker-compose.prod.yml`, `.env.example` is the environment
template; keep the populated `.env` private with mode 0600. Set the required
`HV_PUBLIC_HOST` to the single public hostname (for example
`verwaltung.example.org`). Compose passes it as `HV_ALLOWED_HOSTS` and uses it
in the Traefik router rules. The API healthcheck requests
`http://127.0.0.1:8000/api/health/live` with that value as its `Host` header.

## Password recovery configuration

Password recovery and e-mail invitations work in both deployment modes. Configure the
existing SMTP settings. The origin of the mailed links comes from the configuration and
never from the request Host:

- A custom deployment, and the managed server's app overlay, set `HV_PUBLIC_HOST` as the
  trusted public routing hostname, using the same validation rules as hosted signup. Links
  then always use HTTPS.
- The portable installer (`scripts/self-host.sh`) needs no key: it derives the origin from
  what `init` stored. In HTTPS and proxy modes the links are `https://<domain>`. In local mode they are
  `http://127.0.0.1:<port>` with the port of `init --port`, the address the installation is
  published on, so they open only on the machine that runs it, like the installation itself.
  Use HTTPS or proxy mode when other people must open the links. Compose passes the derived values as
  `HV_PUBLIC_HOST` and `HV_LOCAL_LINK_PORT`; `HV_PUBLIC_HOST` stays a refused key of
  `.env.selfhost`, and so does `HV_LOCAL_LINK_PORT`.
- `HV_LOCAL_LINK_PORT` is used only when `HV_PUBLIC_HOST` is empty or unset, and never in hosted mode,
  which always needs `HV_PUBLIC_HOST` and refuses to start without it. An invalid
  `HV_PUBLIC_HOST` is refused, not replaced by the port.

The public `/api/meta` boolean `mail_available` reports only whether SMTP and a link origin are
usable, with no secrets or SMTP network probe. Login hides “Passwort vergessen?” and the user
page offers no e-mail invitation when it is false or metadata is unavailable. Selfhost setup and
login continue to work without mail.

`POST /api/auth/password-reset` accepts `{email, website}` and returns the same
202 conditional receipt for known, unknown, throttled and mail-unavailable requests.
An unavailable configuration logs one WARNING per application process; subsequent
requests remain generic. Known active, unambiguous accounts get a German link to
`/passwort-zuruecksetzen?token=…`, valid once for one hour. Unknown addresses get no
mail. Each new link consumes earlier pending links. A separate recipient limiter
allows at most three issued mails per normalized address per hour, across IPs;
unknown or unavailable recipients do not count. Both paths perform the same
Argon2 dummy hash and mail construction; SMTP
submission runs after the response. Transport failure logs a generic warning and
keeps the same receipt; SMTP acceptance does not prove delivery.

The page saves the token in tab-local sessionStorage, removes it from the URL and
POSTs only on explicit submit. Reset returns 204 without a cookie or automatic
login. The user signs in with the new password; all old sessions and outstanding
reset links are invalidated. A German confirmation email follows the committed
reset. SMTP failure cannot undo that reset. Self-service/admin password changes
and deactivation also consume pending links. Missing, expired, used and throttled
tokens return the same German 403 refusal. Body/policy errors return a German 422
before token lookup and do not count as confirmation failures; the page retains
the token for correction. Password bounds are 12–128 Unicode code points. The server
strips reset-page queries from its access log; upstream proxies must redact them
too. Request throttling uses `password_reset` (all IP requests); confirmation uses
`password_reset_confirm` (all well-formed IP requests, failures keyed by SHA-256
of the token); `password_reset_recipient` counts issued mails only. The latter
keeps partial counts until a full hour without an issued mail and locks for one
hour after the third, without extending that lock on refusals.
Unit tests capture SMTP; the password-reset scenario sends through the test
Mailpit SMTP service and checks both messages through its API.

Runtime roles cannot read or write `password_reset_request` directly. Issuance
and confirmation use fixed-path SECURITY DEFINER functions that refuse any
non-empty organization context. Tokens are generated in PostgreSQL: 32 random
bytes (256 bits) when pgcrypto is installed at migration time, otherwise two concatenated random
UUIDs (244 random bits). Only the SHA-256 digest is stored. Every 100th accepted
request per process schedules a separate background transaction deleting at
most 100 rows whose expiry or use time is older than seven days. A materialized
CTE selects and locks that batch once with `FOR UPDATE SKIP LOCKED`, so deletion
cannot rescan the limited selection.

Accepted source revision 0145 downgrade refuses while **any** reset rows remain, including used
rows. For an intentional rollback, stop reset traffic/workers, connect using the
operator's migrator credential store, and explicitly invalidate/delete the reset
state before running the normal downgrade:

```sql
BEGIN;
LOCK TABLE public.password_reset_request IN ACCESS EXCLUSIVE MODE;
DELETE FROM public.password_reset_request;
COMMIT;
```

This invalidates every outstanding recovery link; users must request fresh links
after an upgrade. Normal retention cleanup does not clear recent rows for rollback.

## Hosted organization quotas

`backend/app/core/quotas.py` defines `FREE_PLAN`: **2 GiB** retained document
storage, **25 MiB** per upload, **20 properties**, **200 units**, with AI calls using the organization-owned provider key and optional monthly limit described below. The hosted offer does not supply a model key.
`quota_enforcement` selects this plan only in hosted mode. Selfhost has no plan
checks and takes no organization-wide quota advisory or filesystem upload lock;
atomic writes, existing request/upload safety limits and declaration cost controls
remain. Hosted writes lock the organization storage directory inode, shared by
web and worker containers, until transaction cleanup finishes. No lock files
are created, accumulated or included in document backups.
Selfhost creates no filesystem lock files and retains failed-upload bytes for
offline reconciliation rather than risking a concurrent committed duplicate.

The shared 25 MiB file safety cap is
`backend/app/core/document_limits.py:MAX_UPLOAD_BYTES`; upload readers, declaration
defaults, intake inspection and visual input/output bounds derive from it.

To change the hosted offer, edit the documented `FREE_PLAN` constants, run the
quota/budget tests, rebuild, and restart both web and declaration worker processes
from the same release. No new environment tuning keys, paid plans, billing, or
self-service plan changes are introduced. One plan applies to every hosted
organization for storage, uploads and unit/property counts. AI uses the optional organization limit instead of the legacy hosted AI allowance. Existing reviewed Q&A policies may further restrict calls; changing the organization settings does not relax source-security review controls.

Usage is derived from database metadata: stored sizes from attachments, invoice
versions, mandate/property documents, intake originals, letters, visual extracts
(including independently committed attestations) and prepared mail receipts are
summed once per storage URI, including archived and source-restricted
originals. Uploads and quota reads never walk the storage directory. Database
counts include every organization-owned property/unit, regardless of source
grants. Hosted writes serialize quota admission within the organization. New files
are checked before writing and, in hosted mode, removed on transaction rollback;
cleanup failures log a warning, preserve the original error and release the directory
lock. An existing file is admitted at zero additional bytes only when the guarded
reference index already retains it; an unreferenced orphan is charged its full upload
size on reuse. Already retained content is preserved. Mail originals are retained before their
independently committed dispatch receipt, so a request rollback cannot remove a
referenced PDF. File-size and upload-storage refusals return **413**; visual-extract
storage admission and count refusals return **409**, with a structured `detail.code`
and German `detail.message`.
Codes are `QUOTA_STORAGE_EXCEEDED`, `QUOTA_PROPERTIES_EXCEEDED`,
`QUOTA_UNITS_EXCEEDED` and `UPLOAD_TOO_LARGE` (also used by the body safety cap). Authenticated members can read
`GET /api/organizations/quota`; the dashboard shows “Kontingent” and a warning at
90%. Selfhost skips the quota request and renders no quota/loading/error card.

Original deletion is **not reachable through current user workflows**. Classified
mandate originals return 409 and must be archived with a reason; unclassified
mandate originals are frozen in quarantine by revision 0078. Attachment, invoice
and letter retention triggers, revoked DELETE grants and `RESTRICT` foreign keys
also retain originals. No current path deletes property documents or intake
originals. These guards remain unchanged.

The cleanup rule guards **future accepted deletion paths**, such as the import
and deletion work in #23. Only hosted deletion holding both the organization
quota lock and the shared directory lock may queue a local unlink. After the row
is deleted, `organization_document_reference_count(org, storage_key)` counts
all retained references, including source-restricted rows, NULL-sized legacy
letters/mail and visual artifacts/attestations; sizes never decide liveness.
Only zero references permits unlink, and only after the outer commit. Selfhost
deletes the row only: it neither reads usage/references nor queues an unlink.
Rollback cancels removal. Post-commit unlink is best effort: a failure logs a
warning and leaves bytes for operator reconciliation. A process crash between
commit and unlink can likewise leave an orphan; `quota-recount` accounts for
those bytes. No background deletion or retention override is added.

Monthly model costs reuse the Q&A reservation ledger and declaration extraction
runs. Running imports reserve their entire existing per-import ceiling; completed
runs use their recorded cost. Active or expired Q&A reservations retain their
worst-case charge until trustworthy final accounting, except that a question whose
request provably never left the host (the name did not resolve, the endpoint guard
refused the address or the connection could not be made) is finalized at zero: an
unreachable provider does not use up the allowance. A timeout or any failure after the
request may have been written keeps the reservation. A shared organization lock
serializes admission across properties, processes, and both features. Crashed
work can therefore conservatively consume the allowance until reconciled by the
existing worker lifecycle; restarting does not reset it. Calendar-month accounting
includes work that crosses into the current month. Old-month reservations whose
leases expired before this month do not consume the new month's allowance. Existing per-call/token limits
continue to bound actual requests. Refusals return **409** with “Das monatliche
KI-Budget Ihrer Organisation ist ausgeschöpft. Bitte passen Sie das Limit in den
Einstellungen an.” Worker-side and HTTP refusals use `ORGANIZATION_AI_BUDGET_EXCEEDED`.

Before enabling hosted quotas on an existing document store, apply **0146** and
run this one-time reconciliation for each existing organization, with its usual
migrator connection and `HV_DOCUMENT_STORAGE_ROOT` available:

```sh
python -m app.admin_cli quota-recount --org <organization-uuid>
```

The command scans that organization's local originals under the hosted upload
locks and appends URI/byte metadata only for originals without an existing sized
document or mail reference. This avoids permanently charging deletable live rows
through the append-only audit log. Legacy/orphan recount entries are retained
references and remain charged; the command never overrides retention. It does not
change documents or old metadata, delete files, or start any services. Repeating
it is safe and adds no identical reconciliation entries. Run it again after an
operator restores files or investigates originals left by an interrupted write.
New uploads need no recount; their owning document rows supply the size directly.

Product-level organization exports use a separate private artifact directory and
expire after 24 hours. They are not the paired disaster-recovery backup below.
Run `python -m app.organization_export cleanup` regularly in the configured app
environment to remove expired bytes even during periods without export requests.
The same command removes the run directories of imports whose process was killed
(`.organization-imports/`, last changed more than 24 hours ago). No database or
original is changed by that command. Hosted operators must keep
archive storage private and include transient archives in their deletion and
backup-expiry procedures. An import extracts its archive into a private run
directory in the document store, with the originals it will move into place:
each running import needs up to the capacity table's `expanded_bytes` (512 MiB
today) of free space in the document store and gives it back when it ends. Allow
space for one such import per organization that imports at the same time.
Both backups archive the whole document store without an exclusion
(`scripts/server-backup.sh` runs `tar -C /data -cf - .`; `scripts/self-host.sh backup`
archives every entry with `archive_documents`), so `.organization-imports` and
the export artifacts are in them and fall under the same backup-expiry
procedure. The erasure of an organization removes its import run directories.
Organization import and the seven-day deletion workflow
are available. Operators execute due erasure explicitly with
`python -m app.organization_deletion organization-deletion-run`; no deletion worker is started by Compose.
See [organization export](docs/operations/organization-export.md) for the API,
visibility limits, operator procedure and unresolved fresh-install acceptance.

Revision **0146** adds the guarded aggregate function because ordinary source RLS
can hide rows and undercount usage, plus nullable, nonnegative `letter_document.size_bytes`
for new letters (the only original table without size metadata). Prepared mail
receipts use `bytes` in their existing JSON. Old letters/mail are covered by the
reconciliation events. No tables, stored counters, quota overrides or credentials
are added. Downgrade removes the function and reconstructible letter size column,
leaving originals and reconciliation events intact. See
[organization quotas](docs/architecture.md#organization-quotas).

## Hosted signup configuration

For a separately managed hosted deployment, pass `HV_DEPLOYMENT_MODE=hosted`,
`HV_PUBLIC_HOST=your-public-host.example` and the SMTP settings described
under [outbound mail](#optional-document-smtp-t47-no-deployment-authorization).
`HV_PUBLIC_HOST` is the public routing hostname, without scheme, port, credentials,
path, query or fragment; signup links always use HTTPS. It is never inferred from
request Host or forwarded headers. Keep
`HV_ALLOWED_HOSTS` aligned with the public host. The ASGI startup check refuses
hosted mode if this hostname or valid SMTP configuration is missing. Selfhost needs
neither setting for setup/login and returns unknown-route 404 for every signup
API method before body parsing or database access.

Confirmation links use `/signup/confirm?token=…`. The page asks for the chosen password and
posts `{token, password}` on explicit confirmation; there is no GET API side effect. The browser removes it from the URL before the
POST and uses a no-referrer policy. A tab-local `sessionStorage` entry keeps the
token across reloads until success or a 403; retryable errors retain it. Passwords
are never stored there. The application strips the server query scope
for this page before the default Uvicorn access logger sees it; separately managed
reverse proxies must also avoid recording confirmation query strings. Tokens
contain 244 random bits from two PostgreSQL UUIDs (pgcrypto is absent); only
SHA-256 hashes persist, and requests expire 24 hours after submission. Resending
rotates the token while preserving the original expiry,
with one send at most every ten minutes across signup and resend. Pending requests
cannot sign in. Confirmation creates the tenant and owner atomically and returns
the normal session cookie. Existing addresses receive the identical generic 202
without a new pending request or email. Password hashing/verification work is
equivalent for allowed signup paths and SMTP runs only after the HTTP response.
A live pending request keeps the first password hash and names, even after the
cooldown; only an expired request can be replaced by a new submission. Resend
rotates the token without changing credentials. A mistyped password on a live
link returns a retryable 422 and preserves the token; invalid, used, expired or
throttled confirmation returns the generic 403. Success refunds its limiter
reservation, so only failed confirmations remain counted. Runtime roles cannot
read or write `signup_request` directly; guarded SECURITY DEFINER functions issue,
read, rotate, provision and clean up requests and refuse tenant-context calls.
SMTP failure keeps the pending request,
returns the same response and permits retry after the cooldown; SMTP acceptance
is not proof of recipient delivery. Hosted signup acceptance submits over real SMTP
to a digest-pinned Mailpit service in the test compose and in every CI backend shard and hosted scenario job. Its shared
BDD fixture reads back recipient, sender, subject and the link's token through the
HTTP API, then confirms with the emailed token. Missing Mailpit fails acceptance;
FakeSMTP remains in unit tests. See [test setup](features/README.md#running).
Organization names are display names; multiple hosted tenants may share a name,
and signup always creates a separate tenant. The admin CLI retains its existing
name-reuse behavior. Successful confirmation deletes the pending signup data;
the address can register again if its organization and user have been removed.
Every 100th signup per worker opportunistically deletes at most 100 requests
expired for more than seven days, in a separate best-effort transaction.
Independently of that traffic, the always-deployed hosted declaration worker
(`declaration-worker`) calls the same bounded cleanup at most once every 60
seconds per worker process, only in hosted mode: one bounded call
(`lock_timeout` 100 ms, `statement_timeout` 1 s, at most 100 rows with
`FOR UPDATE SKIP LOCKED`) after each import cycle. A failure logs one bounded
line without addresses, does not delay import work and is retried after the
same interval. Eligibility is unchanged: a request becomes eligible after its 24-hour token
validity plus seven more days. Token validity is never reported as physical
erasure and no deletion on a specific day is promised; the guarantee is that a
quiet hosted instance no longer retains never-confirmed addresses indefinitely.

## Hosted retention limits

The hosted privacy notice promises concrete retention limits. The product
enforces the sign-up row itself; the remaining rows are operations duties on
the host:

| Data | Limit | Enforced by | Where to read the effective value | Checked by | Last checked |
| --- | --- | --- | --- | --- | --- |
| Never-confirmed sign-up request | automatic deletion | Product: bounded cleanup in the hosted declaration worker (see above), at most 100 rows per call, 24 h token validity plus 7 days | worker log (`result=SIGNUP_CLEANUP removed=…`), unit tests | product tests in CI | each CI run |
| Server and container logs | 14 days from creation | Operations: today the compose `local` log driver is size-bound only (`max-size 10m`, `max-file 3`, `infra/docker-compose.yml:5-9`), so age is not enforced and quiet-instance logs outlive 14 days. Hosted requirement: run the hosted services with the `journald` log driver and set `MaxRetentionSec=14day` in a drop-in under `/etc/systemd/journald.conf.d/`, so journald vacuuming enforces the age (restart `systemd-journald` to apply; `docker logs` is then unavailable for those services, read with `journalctl CONTAINER_NAME=…`) | `systemd-analyze cat-config systemd/journald.conf` shows the configured value; `journalctl --vacuum-time=14day` deletes older entries at once | owner, at every hosted release | not yet |
| Error reports in the tracker | 30 days from creation | Operations: event retention configured in the tracker project behind `HV_ERROR_TRACKING_DSN`; the product sends no personal data (scrubber) | tracker project retention setting | owner, at every hosted release | not yet |
| Closed support requests | 90 days after closure | Operations: the support mailbox policy; the product stores no support requests | support mailbox retention setting | owner, at every hosted release | not yet |

Nothing in this repository configures the journald driver or rotates logs by
age: the journald drop-in is a host-side setup step. Until the log row above is
checked on the host, the 14-day statement must not be published.

## Login lockout and proxy trust

Login failure limits come from the deployment policy, with a fixed 15-minute
window: attempts reserve both counters before password verification. Selfhost
permits 20 failures per IP and 10 per normalized email before a 15-minute
lockout; hosted permits 10 per IP and 5 per email before a 30-minute lockout.
Repeated hosted lockouts double to at most 24 hours. Correct credentials are
refused while either key is locked or all attempts in its window are reserved.
Active lockouts are not extended by more attempts. Success clears only the email
key and its escalation history, preserving IP failures. An attacker who knows an
email can deliberately lock the victim out with only 5 failures in strict mode,
with escalating hosted waits. A locked IP also counts each refused attempt
against the email key. The victim cannot clear an active lockout by logging in:
they must wait or ask an operator to unlock it as described below.

Escalation resets when the last lockout started strictly more than 24 hours ago
(hosted) or more than one 15-minute window ago (selfhost), even with continuous
traffic. Exactly at that boundary it is retained. State survives restarts. Every
100th login per worker performs one best-effort cleanup batch of at most 1000 rows
idle for over one day, in a separate transaction after the login outcome commits.
Lock/statement timeouts bound cleanup; its failure cannot undo a login outcome.
There is no new scheduled worker or configurable threshold.

All credential failures retain
`401 {"detail":"Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut."}`, with no
`Retry-After` or cookie, and run one Argon2 verification, including the locked path.
A WARNING includes the HMAC key hash and a server-generated request id, never raw
email/IP. HMAC-SHA256 uses a pepper derived from the existing `HV_SESSION_SECRET`;
rotating that secret clears effective throttling state (old rows age out), as
well as invalidating existing session cookies. No new secret setting is needed.

The second factor derives its storage key from the same `HV_SESSION_SECRET`
(like the organization AI key): rotating the secret, or restoring a backup or
staging copy under different secrets, makes every stored TOTP secret
undecryptable and every recovery-code hash unmatchable. Sign-in with the code
then receives the same generic refusal as a wrong code (no 500), and every
affected account needs its second factor reset: an OWNER_ADMIN resets a
colleague's factor in the user administration, and the operator resets a sole
administrator with the [`reset-second-factor` command](#second-factor-reset-by-the-operator);
each person enrols again. There is no recovery of the old factor material.
The German login message is unchanged.

Native IPv6 addresses share a /64 throttle key; IPv4-mapped IPv6 maps to IPv4.
Unparsable client addresses (for example a trusted proxy's `unknown`) share the
constant `invalid` key and still receive the normal authentication response.

The limiter uses `request.client.host`, never an unverified forwarding header.
The existing container entrypoint uses Uvicorn's `--proxy-headers` and
`--forwarded-allow-ips="$FORWARDED_ALLOW_IPS"`. Without proxy middleware/trust the
key is the direct peer. Set `FORWARDED_ALLOW_IPS` to only the addresses/subnets
of proxies that actually front the app, never `*` on a publicly reachable app.
Uvicorn walks the forwarding chain from the trusted end and supplies the resolved
client once; the limiter must not parse it again. The portable stack already
passes `VERWALINO_PROXY_SUBNET` for its dedicated proxy network. The stock Caddy
proxy replaces incoming forwarding headers. Requests to the published loopback
port reach the app through that network's gateway. **In every mode, anyone who
can reach `127.0.0.1:<port>` on the host is trusted for forwarded headers.**
Keep access to that listener restricted. For direct uvicorn development,
use `--no-proxy-headers` when there is no trusted proxy. No additional
`HV_TRUSTED_PROXY_COUNT` is introduced alongside the existing address allowlist.

To unlock an email, run the existing admin CLI in the backend/container environment
as an authorized operator, with `HV_DATABASE_URL_SYNC` pointing to the **migrator**
and the same `HV_SESSION_SECRET` as the app. This command does not bootstrap an
organization and requires no admin password:

```sh
python -m app.admin_cli unlock --email user@example.org
python -m app.admin_cli unlock --ip 203.0.113.5
```

The mutually exclusive options delete only the selected login key using the
app's normalization and HMAC, and report the actual number of deleted rows.
Use any address in the affected /64 to unlock a native IPv6 key. An independently
locked IP must also be cleared or allowed to expire. No runtime unlock endpoint
is exposed.

These deletes reset only the chosen key and its escalation history. Hashes are
scope-specific; submit, resend and confirmation use `signup`, `signup_resend` and
`signup_confirm` respectively, with the
shared limiter/honeypot helpers described in
[auth hardening](docs/architecture.md#43-loginsession-approach-recommendation-decision).
Submit/resend count only their scoped IP buckets for flood protection; only failed
confirmations count toward the confirm IP/email buckets. Five resends cannot lock
an address out of confirmation. Throttled signup/resend retain the generic 202;
confirmation returns the generic 403. The hidden `website` field silently accepts
bots without effects on both signup and resend; confirmation has no honeypot.
`downgrade()` of 0142 refuses while rows exist; operators must
delete the `auth_throttle` rows first.

## Session lifetime

A session cookie verifies for a fixed time after its issue; then the user signs in again.
This optional key is read from the API process environment:

| Key | Default | Meaning |
| --- | --- | --- |
| `HV_SESSION_MAX_AGE_SECONDS` | `7200` (2 hours) | Seconds a session cookie stays valid, counted from its issue. Start-up refuses a value above `2592000` (30 days), the ceiling. |

It is not a `.env.selfhost` key, and neither `docker-compose.prod.yml` nor `infra/docker-compose.yml`
forwards it: a custom deployment passes it to the API container itself, like `HV_DIAGNOSTICS_DIR`.

Signing out ends only the presented session. A validly signed session cookie up to 30 days
old is accepted by the sign-out regardless of `HV_SESSION_MAX_AGE_SECONDS` at that moment,
and the sign-out is recorded unless the user no longer exists or the organization is being
erased (such sessions cannot authenticate anyway). Authentication continues to follow the
value in force. A recorded sign-out is kept for at least 30 days plus five minutes after the
cookie's issue, so raising the value (including restoring it after a temporary reduction)
revives no cookie that was signed out on this build or a later one.
The retention does not change with the value (one row of about 100 bytes per sign-out).
A sign-out made on an earlier build (v0.5.1 and before) was remembered only for the maximum
age of that time plus five minutes, and its row may already be
gone: do not raise the value within 30 days of the upgrade. Rotating `SESSION_SECRET` instead is
not a remedy, see [Rotating the session secret](#rotating-the-session-secret). See
[architecture 4.3](docs/architecture.md#43-loginsession-approach-recommendation-decision) and
[users and access](docs/operations/users-and-access.md).

## Rotating the session secret

Rotate `SESSION_SECRET` (`HV_SESSION_SECRET` in containers) only when it may have been exposed:
whoever holds it can forge a session cookie. It is no way to sign one person out (a password
change, a reset or a deactivation does that) and no remedy for the session-lifetime caveat above.
A rotation replaces the value in the private configuration for the web service and every worker that
receives it, and it destroys the following; nothing else is keyed with the secret (passwords,
business data and documents do not depend on it):

| What | Effect | Recovery |
| --- | --- | --- |
| Sessions and signed tokens | Every session cookie, the pending token of a two-step sign-in and the list cursors and page tokens of open browser tabs stop verifying. | Nothing to do: everyone signs in again, a reloaded page issues new tokens. |
| Second factors | Every stored authenticator secret is undecryptable and every recovery-code hash no longer matches, so a code or a recovery code is refused like a wrong one. In the hosted offer the factor is mandatory, so every account is affected; self-hosted, the accounts that enrolled one. | Reset each affected account: an `OWNER_ADMIN` resets a colleague in the user administration („Zweiten Faktor zurücksetzen“), the operator resets an administrator who cannot sign in with the [`reset-second-factor` command](#second-factor-reset-by-the-operator). Each person enrols again; the old factor cannot be recovered. |
| Stored AI keys | Every organization's key is unreadable: the settings page answers 503 „Der gespeicherte KI-Schlüssel kann nicht entschlüsselt werden. Bitte hinterlegen Sie ihn erneut in den Einstellungen.“; the declaration worker logs one `AI_KEY_UNREADABLE` line per organization and the invoice and inbox stages report `ai_key_unreadable` instead of reading. | No operator step recovers a key: the administrator of each organization enters it again in „Einstellungen“. |
| Sign-in throttle | The pepper of the lockout keys changes, so the current lockout state is cleared. | None needed. |

Before rotating, tell the organizations' administrators and have the reset command ready: when every
administrator of an organization has a second factor, nobody inside can reset the others. After the
restart, reset one administrator per organization with the command (a hosted reset follows the
confirmation rule of that section); that administrator resets the colleagues. Restoring a backup
or a staging copy under a different secret has the same effect.

## Second-factor reset by the operator

A sole `OWNER_ADMIN` who lost the authenticator **and** the recovery codes cannot
sign in, and no administrator inside the organization can reset the factor. The
same happens to a sole administrator after the deployment's secret changed
(see above). The operator removes the factor on the host with the admin CLI; no
web route exists. The command needs only the **migrator** connection
(`HV_DATABASE_URL_SYNC`), not the session secret. The `bootstrap` service of the
installer's Compose project already starts `python -m app.admin_cli`, so its
arguments follow the service name. Compose requires three values for the
`app` service even when only `bootstrap` runs; the installer exports them the
same way. On a portable installation in local HTTP mode, from the checkout
(`.env.selfhost`, or the file named by `VERWALINO_CONFIG`):

```sh
VERWALINO_ALLOWED_HOSTS=localhost,127.0.0.1 VERWALINO_COOKIE_SECURE=false \
VERWALINO_COOKIE_NAME=hv_session \
docker compose --project-name verwalino --env-file .env.selfhost \
  -f infra/docker-compose.yml --profile ops \
  run --rm --no-deps -T bootstrap reset-second-factor \
  --email admin@example.org --reason "<date, channel, ticket>"
```

In HTTPS and proxy modes use `VERWALINO_ALLOWED_HOSTS=<domain>,localhost,127.0.0.1`,
`VERWALINO_COOKIE_SECURE=true` and `VERWALINO_COOKIE_NAME=__Host-hv_session`.
On the hosted server (production project `verwalino`, checkout
`/srv/verwalino/app`):

```sh
cd /srv/verwalino/app
VERWALINO_ALLOWED_HOSTS=app.verwalino.de,localhost,127.0.0.1 \
VERWALINO_COOKIE_SECURE=true VERWALINO_COOKIE_NAME=__Host-hv_session \
docker compose --project-name verwalino \
  --env-file /srv/verwalino/config/.env.selfhost \
  -f infra/docker-compose.yml --profile ops \
  run --rm --no-deps -T bootstrap reset-second-factor \
  --email admin@example.org --reason "<date, channel, ticket>"
```

Inside a backend container or checkout whose `HV_DATABASE_URL_SYNC` names the
migrator, the same command is
`python -m app.admin_cli reset-second-factor --email ... --reason ...`, like the
`unlock` calls above.

The address is normalized like at sign-in. In one transaction the command
removes the account's second factor (also an unfinished enrolment) and its
recovery codes, raises the account's `session_version` so that every session
opened before it ends, and writes one audit event `OPERATOR_RESET_SECOND_FACTOR`
for the account's organization, without an acting user, with the time and the
stated reason. The reason names the request (date, channel, ticket reference),
never a person's name or contact detail, a code, a secret or a password: the
audit event is retained after the organization is erased, and erasure scrubs only
identifiers it knows, not free text. It has 1 to 500 characters and no control
characters (newline, tab, escape); the command refuses such a value before it
connects.
An unknown address changes nothing and exits with status 1; an account without a
second factor is reported and left unchanged, without an event. The audited
reset function of the application accepts only the interactive runtime, which is
why the operator path is the migrator, like the other admin commands; no grant
is widened.

In the hosted offer the account has to enrol again before it reaches the
application; self-hosted, the password alone signs in again (the factor stays
optional). Hosted operators run the command only after the request came from the
account's own sign-in address and was confirmed through the second contact stated
in the legal notice; self-hosted, whoever has shell access to the host decides.
An account that is also locked by failed attempts additionally needs
`unlock --email` (see [Login lockout and proxy trust](#login-lockout-and-proxy-trust)).

## Install in one command

For a **new** Linux server or macOS/Linux laptop with Bash, OpenSSL, Docker
Engine/Desktop, Compose **>= 2.24**, `curl` or `wget`, and `sha256sum` or
`shasum`. Docker must already be running and accessible to your user. The
script does not use sudo or install system packages. Choose a Docker context
without an existing Verwalino installation; only one installation per context
is supported. Do not run this on an existing production host.

**Release status:** this command is the intended way to self-host. Published releases
carry the installer assets, and the image on GHCR can be pulled without a login. The clean-host acceptance of this path, started
from `install.sh` on a fresh VM and carried through browser setup, sign-in and
restart, is not claimed here (#6).

On a laptop, open Docker Desktop first, then run:

```bash
curl -fsSL https://github.com/itskeKs/verwalino/releases/latest/download/install.sh | bash -s --
```

The default directory is `./verwalino`; the app listens only on
`http://127.0.0.1:18080`. For a different directory/port, append
`--dir "$HOME/apps/verwalino" --port 19080`. PostgreSQL has no published port.

On a new server, point the domain's A/AAAA records at it (remove an unusable
AAAA record), make TCP 80/443 reachable and ensure those ports are free:

```bash
curl -fsSL https://github.com/itskeKs/verwalino/releases/latest/download/install.sh | bash -s -- --https verwaltung.example.org
```

Caddy provisions HTTPS. Open the printed HTTPS `/setup` URL once DNS and
certificate issuance are ready. Enter the separately printed one-time token,
organization, administrator details and password twice to reach the dashboard.
Keep the terminal output private: the token expires after 24 hours and is never
saved by the installer. [Browser setup and operational limits](#portable-docker-first-installation)
also apply to this path.

The script checks prerequisites, resolves the latest stable tag through the
GitHub API (without jq), and downloads that tag's assets. To pin a release,
append `--version vX.Y.Z` with a real published version; prereleases and other
tag formats are refused. It verifies **every payload file** against
`SHA256SUMS`, including `install.sh` and `IMAGE_DIGEST`, before running the
downloaded helper. If cosign is installed, it first verifies the checksum
signature against the exact release workflow identity and GitHub OIDC issuer;
failure stops installation. Without Cosign, the installer says the signature
check is optional, prints a manual verification command and continues installing
after verifying the checksums. Checksums detect corruption;
the signature authenticates the checksum file. The piped bootstrap itself runs
before it can check its downloaded copy; use the manual path below to verify
the script before executing it.

The verified `IMAGE_DIGEST` pins the multi-platform GHCR image without a
registry lookup. The script runs `scripts/self-host.sh init --image
ghcr.io/itskeks/verwalino@sha256:…`, forwarding `--port` and either `--https` or
[`--proxy`](#behind-your-own-reverse-proxy) when supplied, then `start`.
If that release's helper advertises `doctor` in its help, the installer runs it
after `init` creates the config and before `start`, stopping if it fails. Before
`init`, the installer explains that it configures, checks and starts Verwalino
automatically. Immediately before `start`, it prints „Verwalino wird jetzt
gestartet. Das kann einige Minuten dauern.“
After a successful `start` it prints the absolute installation directory as a `cd`
command, then `bash scripts/self-host.sh status` and, when the helper has it, `doctor`.
All installation files and any temporary signature cache stay under `--dir`;
the script does not send telemetry. Docker pulls images and creates the existing portable stack's
volumes/networks as described below. It does not clone the source or build the
application on the host.

Init creates `.env.selfhost` with fresh secrets and mode 0600.
A non-empty `--dir` (default `./verwalino`) without `.env.selfhost` is refused
unless `--force` is given. An existing config blocks the installer before
downloading anything. To retry a failed start, rerun with **the same `--version`
and `--dir`**, plus `--force`; omit
`--https`, `--proxy` and `--port`. The existing config is kept byte for byte, and a
different image digest is refused. This is a retry, not an upgrade mechanism.
Use the installed helper for normal operations:

```bash
cd verwalino
bash scripts/self-host.sh status
bash scripts/self-host.sh start  # Also replaces a lost, unused setup token.
bash scripts/self-host.sh stop   # Keeps all data.
```

### Release assets and manual verification

Each stable GitHub Release carries flat assets; the installer arranges them
into the directory layout the helper and Compose file require. The helper reads
nothing else from the installation directory except what it creates itself (the
private configuration and `backups/`); `backup`, `update` and `restore` run their
archive code from the app image. The helper of v0.1.0 to v0.5.0 did not: see
[Installations made with a release up to v0.5.0](#installations-made-with-a-release-up-to-v050).

| Release asset | Installed path | Verification |
| --- | --- | --- |
| `install.sh` | `install.sh` | SHA256SUMS |
| `self-host.sh` | `scripts/self-host.sh` | SHA256SUMS |
| `docker-compose.yml` | `infra/docker-compose.yml` | SHA256SUMS |
| `Caddyfile` | `infra/Caddyfile` | SHA256SUMS |
| `prod-init.sh` | `infra/db/prod-init.sh` (database role bootstrap bind mount) | SHA256SUMS |
| `env.example` | `env.example` (reference only; not sourced or copied to config) | SHA256SUMS |
| `IMAGE_DIGEST` | `IMAGE_DIGEST` (one `sha256:…` index digest) | SHA256SUMS |
| `SHA256SUMS` | `SHA256SUMS` (seven flat payload names) | Keyless signature |
| `SHA256SUMS.sigstore.json` | `SHA256SUMS.sigstore.json` | Sigstore certificate, signature and transparency proof for SHA256SUMS |

On a connected machine, download and verify a chosen release before executing
its installer. Install [cosign](https://docs.sigstore.dev/cosign/system_config/installation/)
first; the blob verification follows [Sigstore's verification guide](https://docs.sigstore.dev/cosign/verifying/verify/).
`v1.2.3` below is an example, not a claim of an existing release:

```bash
tag=v1.2.3  # Replace with a published stable release that has these assets.
mkdir -p verwalino-bundle
cd verwalino-bundle
for file in install.sh self-host.sh docker-compose.yml Caddyfile prod-init.sh env.example IMAGE_DIGEST SHA256SUMS SHA256SUMS.sigstore.json; do
  curl -fsSL -o "$file" "https://github.com/itskeKs/verwalino/releases/download/$tag/$file"
done
# On macOS, replace sha256sum -c below with shasum -a 256 -c.
# The chain stops before execution if signature or checksum verification fails.
cosign verify-blob --bundle SHA256SUMS.sigstore.json \
  --certificate-identity "https://github.com/itskeKs/verwalino/.github/workflows/release-image.yaml@refs/tags/$tag" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS &&
sha256sum -c SHA256SUMS &&
bash install.sh --version "$tag" --dir ../verwalino
```

To reuse local assets, add `--offline-bundle "$PWD"` to the final command.
With cosign on PATH, offline verification also requires an independently
trusted **`trusted_root.json`** in that bundle directory. Provision Sigstore's
service keys/certificates on the connected machine through your trusted
Sigstore tooling and transfer them alongside the verified assets. This is
operator trust material, **not a release asset authenticated by its own
checksum**. The installer supplies it with cosign's `--trusted-root` so
verification does not fetch service keys. Missing trust material fails before
cosign runs. The online path lets cosign obtain its trust roots online.

`--offline-bundle DIR` with explicit `--version` uses local assets without API,
asset or registry-discovery requests from the wrapper. The subsequent `start`
still uses Compose's pull and needs registry access, including GHCR for the
app and the PostgreSQL/optional Caddy image sources. The unchanged helper does
not provide fully air-gapped image provisioning. The fresh-VM
setup/login/restart run from `install.sh` and the real domain/TLS run remain
maintainer acceptance steps (#6).

## Install matrix

[Install matrix](.github/workflows/install-matrix.yaml) runs at **04:00 UTC**
(after the scenario nightly), through `workflow_dispatch`, and after a pushed
`v*` tag. Tag runs build that tag's checkout independently; they do not wait for
the release workflow or test published release assets. There is no PR trigger.
Only `contents: read` is granted; no images, tags, releases or issues are published.

The default matrix uses native **Ubuntu 22.04 and 24.04 amd64** runners.
Set the repository variable `INSTALL_MATRIX_ARM64=true` to include native
`ubuntu-24.04-arm`; leaving it unset avoids allocating that runner. Public
repository standard runners are free; private repository usage may be billed
under [GitHub's runner pricing](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
Debian 12 is a commented slot: a nested Docker daemon requires privileged mode,
and sharing the Ubuntu host daemon would exercise its networking and bind mounts
rather than a Debian Docker host. This matrix uses no privileged containers.

Each job builds this checkout's image natively. Because `install.sh` pins the
GHCR repository name and `start` pulls it, the disposable runner temporarily
serves **its own TLS registry** as `ghcr.io` through `/etc/hosts` and a private
Docker trust certificate. The build happens before that override (uv's base
image comes from real GHCR). No credentials or real GHCR push are involved.
The checkout image is pushed through `localhost:443` because a push to the
`ghcr.io` name was observed reaching real GHCR despite the hosts override; the
installer pulls the same manifest through `ghcr.io`, and its digest is read from
the local registry API.
The local manifest digest goes into `IMAGE_DIGEST`;
`scripts/build-release-bundle.sh` supplies the same seven payloads and checksum
manifest as the release job. Checkout bundles are deliberately unsigned and
scenario children omit cosign from PATH; release signature verification remains
covered by the existing installer contracts. This does not verify release signing,
anonymous downloads, multi-platform publication or public TLS.

`scripts/install-scenarios.sh` runs these six dependent scenarios in order:

| Scenario | Pass criteria |
| --- | --- |
| Fresh install reaches setup | One `install.sh --version v0.0.0 --offline-bundle … --dir … --port …` command succeeds; `/api/health/ready` succeeds; `/api/setup` says `required: true`; `/setup` serves HTML; the setup URL, token and data directory were printed. The database and an app-written probe file are present in the two bound subdirectories. |
| Second run is harmless | The same command refuses with the `--force` hint; retry with `--force` and no port option succeeds, every release and configuration file is unchanged, and readiness still succeeds. |
| Busy port is refused | Stop the instance and occupy its app port with a dummy listener. Both a new init and an existing start refuse with `Port … ist bereits belegt. Wählen Sie mit --port einen freien Port oder beenden Sie den Dienst, der ihn belegt.` No installation containers run. |
| Restart keeps data | Start, create an admin through the CLI with stdin password, log in, then stop. The disposable VM runs `docker compose down -v` and checks both bind mounts before starting again. The same administrator logs in with the same user and organization identity. |
| Restore returns to the backup | Outside `infra/data/`, the installation holds exactly the release payload and the private configuration. `backup` of the running instance publishes one archive in `backups/`. A second organization with its own administrator is created after it and can log in. Stop, `restore <archive> --yes`, start. That administrator's login returns `401`, and the first administrator logs in again with the same user and organization identity. |
| Named volumes move into the data directory | The running installation is removed and the data directory emptied. With the Compose file of the older layout (derived from the installed one: the two bind mounts become the Compose volumes `pgdata` and `documents`, as in v0.6.0) the stack runs on `verwalino_pgdata` and `verwalino_documents`: administrator, documents with known content written as the app user. After the last login the row count of every table and the SHA-256 of every document are recorded, the Compose file of this release is put back, and [`move-data`](#existing-installations-with-named-volumes) runs. Before any request after it, every count is equal, every document has the same SHA-256 and belongs to 10001:10001, and the directory of PostgreSQL belongs to 70:70 with mode 0700 (read from its own entry: the files of a running PostgreSQL are never walked or hashed). Both volumes are still listed by `docker volume ls`, and the administrator logs in with the same identity. With the instance stopped, everything in `postgres/` belongs to 70:70, a second `move-data` is refused, and a listing of the data directory with owners, modes and SHA-256 is identical before and after. The instance starts again. |

The restart scenario checks that the database and document probe survive
removal of the containers and their named volumes. The
restore scenario runs the helper exactly as `install.sh` lays it out, so a
helper that reads a file only a checkout has (as the archive step did before
#880) fails its `backup` step. The archive module runs from the image under test.

An existing `verwalino` container or volume blocks the run before any installation
operation. A failed scenario fails the job and skips dependent scenarios.
Cleanup terminates the dummy listener, calls the installed helper's
`stop`, removes its containers, removes the two named volumes of the sixth
scenario (the installer never does) and deletes the temporary installation and
its container-owned data. A failed teardown retains the installation and
reports its path. Use the matrix only in its disposable Docker context.
Setup tokens, generated admin passwords and sessions are not put in the report.

The Actions run contains **`install-<os>-<UTC date>`** artifacts retained for
**90 days**, with `summary.md` also shown in the job summary. `scenarios.json`
matches the nightly BDD reporter's shape: `{run, scenarios}`; run metadata has
`started`, `finished`, `git_sha`, `mode` and `runner`. Every scenario has
`feature: "install"`, `scenario`, `tags`, `steps`, `outcome`, `duration_s`,
`error` and `artifacts`. Steps have `keyword`, `name`, `outcome`, `duration_s`
and `error`; errors are null or `{type, message}`. Failed scenarios attach
relative paths to helper `status` output and bounded, non-colored Compose logs.
An unsuccessful artifact capture is recorded in the corresponding file.

TODO matrix entry: **update N-1 → N** after #9 / PR #76, which needs two images.
It is not executed or counted as passing.
The #15 reporter (`scripts/scenario_issues.py`, PR #89) is absent on this branch.
Once available, the intended reporting step consumes this JSON and its uploaded
artifacts with run URL/OS provenance in a separately authorized issue-writing
context. No issue-filing step is active yet.

To reproduce locally, use a **new disposable Linux VM**, with Bash 5, Python 3,
OpenSSL, curl, netcat-openbsd, Docker and Compose >= 2.24. Never use the
production host or this project's test database. In the VM console, check out
the revision to test and execute the workflow's native image build and
runner-local TLS registry steps (substitute a private temporary directory for
`RUNNER_TEMP`). Those steps export the checkout image's `DIGEST`. Then run:

```bash
DIGEST="$DIGEST" bash scripts/build-release-bundle.sh ./checkout-bundle
printf '{}\n' > ./checkout-bundle/SHA256SUMS.sigstore.json
bash scripts/install-scenarios.sh --version v0.0.0 \
  --bundle ./checkout-bundle --report ./report
```

The command runs the six scenarios together against that VM's Docker daemon.
Inspect `report/summary.md` and failure artifacts, then discard the VM. Do not
reuse retained volumes as a fresh-install test. On the development machine,
run only `python3 -B scripts/test-install-scenarios.py` or `make test-installer`:
they use fake Docker/curl and need no database. The first real matrix run is
still pending; local contracts do not establish real installation success.

## Portable Docker first installation

`infra/docker-compose.yml` provides the portable stack and replaces the obsolete
development-only :5433 database starter; development and
backend tests still use **only** `infra/docker-compose.declaration-test.yml`
and `scripts/test-env.sh`. Never run the portable stack as a test database or
on the existing production Docker host. Agent execution of this stack or an
isolated Caddy validation container requires separate authorization and must
satisfy the narrow exceptions in `AGENTS.md` and the installed guard. Local
installer contracts simulate Docker. The [install matrix](#install-matrix)
runs the portable stack on disposable CI runners.

Prerequisites: Linux or macOS with Bash (including macOS Bash 3.2), OpenSSL, Docker Engine >= 24
(or Docker Desktop with that engine) and Compose >= 2.24 (including later major releases).
From a reviewed checkout:

```bash
bash scripts/self-host.sh init
bash scripts/self-host.sh start
```

No host Python, Node, uv, API key, external proxy network or SMTP account is
required. By default, `start` builds the checked-out Dockerfile (including its
frontend checks). The release workflow publishes to `ghcr.io/itskeks/verwalino`
for `linux/amd64` and `linux/arm64`. A native arm64 installation from a published
image of `main`, selected by digest, was accepted on a Raspberry Pi 4 (Debian 13,
Docker 29, Compose 5): first start, browser setup, restart, backup and restore (#6);
the same run with a release's digest and `cosign verify` is still open there.
[Find and verify a release's digest](#published-image-verification)
before selecting it on first init:

```bash
bash scripts/self-host.sh init --image 'ghcr.io/itskeks/verwalino@sha256:<64-hex-digest>'
```

The installer generates five distinct 256-bit hexadecimal secrets in
`.env.selfhost`, mode 0600. Keep this file private and back it up. It is neither
sourced as shell code nor passed wholesale into containers. Init does not
rotate credentials or overwrite an existing file; a repeat with configuration
options is refused. Symlinks, unsafe permissions, unknown/duplicate/missing
keys, malformed domains and non-digest remote images fail closed.
`VERWALINO_CONFIG=/absolute/private/path/.env.selfhost` changes its location,
not the Compose project. Only `.env.*` filenames are accepted and these are
excluded recursively from Git and Docker build contexts. Do not run with shell
tracing or print the environment/config in support logs.

The Compose project is always **verwalino**. PostgreSQL and documents use
[host directories](#portable-data-directory). Caddy retains the project-owned
`caddy_data` and `caddy_config` volumes. Only one portable installation per Docker
context is supported.
Keep the checkout and file paths stable: moving bind-mounted infrastructure
files may cause Docker to recreate containers. An interrupted operation can
leave `<config>.lock`; remove that empty directory only after verifying no
installer operation is active. A partial/absent config on an existing database
requires restoring the original config, not regenerating different passwords.

Start order is build/pull -> prepare document-directory ownership -> database readiness -> stop existing app writers
-> one-shot migration -> setup-token issuance when empty -> app readiness
(DB and document-store probe) -> optional Caddy. Migration, build, database or app failures return nonzero without a
success message. A failed migration leaves the web app stopped; no automatic
schema downgrade, restoration or container rollback is attempted. Do not use
`start` as an unreviewed version upgrade. The migration and bootstrap services
alone receive the migrator URL; app runtime gets only app_rw/app_review.
PostgreSQL has no published port and runs on an internal backend network.

Default local mode publishes only **127.0.0.1:18080**, without secure-cookie
requirements over HTTP. `init --port 19080` selects another loopback port.
Init and start refuse an occupied app port with `Port … ist bereits belegt.
Wählen Sie mit --port einen freien Port oder beenden Sie den Dienst, der ihn belegt.` before creating configuration or
starting services. Start permits the app's own listener on a running instance.
Do not expose this HTTP listener publicly or tunnel it as a production endpoint.
For public access, use [your own reverse proxy](#behind-your-own-reverse-proxy)
or choose HTTPS with the bundled Caddy at init.

```bash
bash scripts/self-host.sh init --https verwaltung.example.org
```

Configure A/AAAA records correctly (remove an unusable AAAA record); open TCP
80/443 and ensure no other proxy uses those ports. Caddy redirects HTTP to HTTPS
and persists certificates. The app uses secure `__Host-` session cookies,
explicit allowed hosts, security headers and a 30 MB proxy upload limit. The
loopback diagnostic listener remains published, but use the HTTPS URL to log
in. Uvicorn trusts the dedicated private proxy subnet (default `172.30.97.0/28`),
including its gateway for [requests to the loopback port](#login-lockout-and-proxy-trust)
in every mode. If the subnet conflicts with a host/VPN/Docker route,
choose an unused aligned private /24 through /28 at init with
`--proxy-subnet 192.168.240.0/28`; `doctor` reports an overlap with an existing
Docker network before `start`, and an installation that exists already follows
[Changing the proxy subnet](#changing-the-proxy-subnet). The script reports certificate provisioning
as pending, not as a successful TLS/Internet reachability check. The stock
Caddy configuration relies on the persistent application login limiter described
above; it does not replicate Traefik's separate alpha middleware.

During `start`, a successful database migration produces one line, „Datenbank
wurde migriert.“ If the migration fails, `start` prints its full output to stderr
and exits with the migration's status before preparing browser setup.
The installer prints German errors and progress. The bootstrap help
(`install.sh --help`) is in English. The portable helper's own help and
messages for `init`, `start`, `admin`, `diagnose`, `status`, `doctor`, `stop`,
`move-data`, `backup`, `restore` and `update` are in German, including recovery
instructions and exit messages about cleanup or the installation lock.
The app container still uses English
for `admin` results (organization created or user already exists), `admin`
argument and password policy errors, and the `diagnose` failure message
`Diagnostics collection failed; no bundle created.`
The image's archive module (`app.selfhost_backup`), which `backup`, `restore`
and `update` run in the app container, also still prints English: its refusals
of an archive or of a leftover `.restore-*` directory, its warnings and the
document state lines inside the helper's German recovery output. One refusal is
German: [the one of an archive whose schema is newer than the image](#portable-backup-and-restore).
Docker prints its own output. The token line keeps
its label `Setup token: ` so the previous release's
`scripts/deploy-server.sh` can still redact the token during deployment.

On a database with no organization, `start` prints a `/setup` URL and a new
256-bit **Setup token** exactly once after app readiness. Open that URL, enter
the token, organization, administrator name/email and a password (12–128
characters, repeated). Successful setup signs you in and opens the dashboard.
The token is never in the URL, private config or application logs; only its
SHA-256 digest is retained in the private singleton `setup_token` table. Do
not include terminal output in support logs. It expires after 24 hours; run
`start` again to replace a lost/expired token and invalidate the previous one.
A failed start does not print a token; retry `start` to issue another one.
Once any organization exists, no token is issued, the form redirects to login,
and non-GET setup requests return the same 404 body as unknown API GET routes.
Wrong, consumed or expired tokens receive one generic German 403 response; invalid fields
receive 422. Leading/trailing spaces in the token and organization/admin names
are trimmed; control characters in these fields and the admin email are rejected. If the initial
setup-status request fails, login and signed-in pages remain available; reload
after connectivity recovers to open setup on a fresh installation.
Signup remains deferred to #19. Application login lockout is enabled in every mode.

CLI bootstrap remains the alternative:

```bash
bash scripts/self-host.sh admin --org "My property management" --email admin@example.org
```

It uses the migrator role and invalidates any pending setup token in the same
transaction. Admin bootstrap prompts for the password twice without echo and
transmits it only via stdin. There is no default password.
Existing users are left unchanged by the existing admin CLI; it is not a password-reset tool.
For automation feed a newline-terminated password from a secret manager to
`admin --org ... --email ... --password-stdin`; never place it in arguments,
checked-in files, or an `echo` command in shell history.

Use `status` for container status and `stop` to stop without deleting any data:

```bash
bash scripts/self-host.sh status
bash scripts/self-host.sh stop
```

Use `update` for a reviewed version change with a retained backup and automatic
recovery; see [portable update and recovery](#portable-update-and-recovery).
There is deliberately no destroy command or unattended update scheduler. An older image
is not a schema rollback. Version upgrades require a reviewed migration and
recovery plan.

### Behind your own reverse proxy

Use proxy mode when an existing reverse proxy terminates TLS on the Docker host.
For a new installation, run `bash install.sh --proxy verwaltung.example.org`
with a release that supports this mode, or run these commands from a checkout.

```bash
bash scripts/self-host.sh init --proxy verwaltung.example.org
bash scripts/self-host.sh start
```

Choose either `--proxy` or `--https`. Both require a lowercase DNS hostname
without a scheme or port. In proxy mode, `start` prints the public address
(`https://verwaltung.example.org`) and the HTTP upstream
(`http://127.0.0.1:18080` by default). Use the public address for setup and
sign-in. The app allows the domain, `localhost` and `127.0.0.1` and sets the
`Secure` cookie `__Host-hv_session`. The stack leaves ports 80 and 443 to your
proxy. Startup, update and rollback leave the bundled Caddy disabled.

**Switching from local HTTP.** Keep the existing private configuration
(`.env.selfhost` by default) and change only these two entries in place.

```dotenv
VERWALINO_MODE=proxy
VERWALINO_DOMAIN=verwaltung.example.org
```

Run `bash scripts/self-host.sh start`. `init` never reconfigures an installation.
Everyone signs in again once because the cookie name changes from `hv_session`
to `__Host-hv_session`. An installation in HTTPS mode runs
`bash scripts/self-host.sh stop` before the change; otherwise the bundled Caddy
keeps running on ports 80 and 443.

**Proxy settings.** Point DNS at the proxy and serve the domain over HTTPS.
Forward all paths to the printed upstream, preserving `Host`. Replace incoming
`X-Forwarded-For` with the client address and set `X-Forwarded-Proto` to `https`.
Anyone who can reach the host's loopback port is trusted for these headers
in every mode. Limit request bodies to 30 MB and set all five response headers
shown below to match [the bundled Caddyfile](infra/Caddyfile). Substitute your
domain, certificate paths and configured loopback port in the examples.

#### nginx

```nginx
server {
    listen 443 ssl;
    server_name verwaltung.example.org;
    ssl_certificate /etc/letsencrypt/live/verwaltung.example.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/verwaltung.example.org/privkey.pem;
    client_max_body_size 30000000;

    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy no-referrer always;
    add_header Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'" always;

    location / {
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_pass http://127.0.0.1:18080;
    }
}
```

Keep all `add_header` directives at the same level. By default,
[nginx inherits them](https://nginx.org/en/docs/http/ngx_http_headers_module.html#add_header)
only if the current level defines none of its own. A single `add_header` inside
`location` would drop HSTS and the other headers set on `server` for that location.

#### Caddy

For this HTTP upstream, [Caddy's default forwarding rules](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#defaults)
preserve `Host` and set both forwarded headers.

```caddyfile
verwaltung.example.org {
    request_body {
        max_size 30MB
    }
    header {
        Strict-Transport-Security "max-age=31536000"
        X-Content-Type-Options nosniff
        X-Frame-Options DENY
        Referrer-Policy no-referrer
        Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
        -Server
    }
    reverse_proxy 127.0.0.1:18080
}
```

After startup, run `bash scripts/self-host.sh doctor`. It checks the loopback
port and uses curl with an eight-second timeout to check the public health
endpoint. Missing curl, a failed request, a response other than HTTP 200 or
a missing [security header](#portable-troubleshooting-start-with-doctor) yields
a warning. It skips the Caddy, DNS, port 80/443 and certificate checks.

### Portable data directory

The default host directory is `infra/data` relative to the installation root,
next to `infra/docker-compose.yml`. A successful `start` prints
„Datenverzeichnis“ and the paths to both subdirectories.

| Subdirectory | Holds |
| --- | --- |
| `postgres/` | PostgreSQL data. PostgreSQL's container entrypoint sets the required owner and permissions. |
| `documents/` | Uploaded and generated documents. On each start the installer sets the directory owner to the app's UID and GID `10001:10001`. |

For a fresh installation on another disk, add
`VERWALINO_DATA_DIR=/absolute/path/to/data` to `.env.selfhost` after `init` and
before `start`. The path must be absolute and contain no whitespace, colon or
dollar sign. `init` omits this optional key. The installer reads it from the
private configuration, ignoring values exported in the shell.

`start` and `restore` create the missing `postgres/` and `documents/` subdirectories,
including the default `infra/data` itself. A configured directory must already exist,
for example because its disk is mounted: otherwise both commands refuse before running
Compose and change nothing. The containers bind these directories without letting Docker
create them, so a missing directory stops the container instead of beginning with an
empty database. An existing empty directory is not detected: when the configured path
is the mount point of a disk that is not mounted, `start` creates the subdirectories
there and begins with an empty database, so configure a directory below the mount point.

For the portable stack, `docker compose down -v` leaves the bound PostgreSQL
and document files on disk while removing Compose volumes such as Caddy state.
Use the installer's [backup and restore](#portable-backup-and-restore) and keep
the private configuration with your backups.

#### Existing installations with named volumes

Releases before the portable data directory keep the database and the documents in the Docker
volumes `verwalino_pgdata` and `verwalino_documents`. When the Docker project still has such a
volume and the configured `postgres/` directory is missing or empty, the installer refuses
`start`, `admin`, `backup`, `restore` and `update` before running Compose: a start would begin
with an empty database. The message names the volumes, the directory and the command that moves
the data: `bash scripts/self-host.sh move-data`. `status` and `stop` still work. The original
Compose file and installer of a named-volume release keep starting the volumes, and the volumes
stay untouched by everything described here. Image-only updates of older release-bundle
installations retain the compose file and installer they shipped with. The
[managed hosted stack](#production-app-mode-and-mail-opt-in) keeps its named volumes: the move is
not part of any deploy, and for the hosted production instance and the instance on the owner's Mac
it runs only on the owner's explicit go-ahead, never automatically.

**Prerequisites.**

- The installer (`scripts/self-host.sh`) and the Compose file (`infra/docker-compose.yml`) of the
  release that has the data directory are in place, with the private configuration unchanged. A Git
  checkout gets them with the release tag. For an installation made by `install.sh` from an older
  release no procedure is documented that brings both files onto a newer release: `install.sh --force`
  refuses another version, and [Installations made with a release up to v0.5.0](#installations-made-with-a-release-up-to-v050)
  replaces the script only.
- The image named by `VERWALINO_IMAGE` in the private configuration is on this host: the backup and the
  copy run in it and pull nothing. `move-data` does not change the image. The start at the end migrates the
  database to the release target of that image. A newer image comes after the move, with
  [`update`](#portable-update-and-recovery), which refuses until the data has been moved.
- The containers of the old installation still exist, the database container at least. After
  `docker compose down` start the installation once with the installer and Compose file of the
  release it was installed with; `move-data` refuses without the container and starts no database of its own
  on the old volume.
- `<data>/postgres` and `<data>/documents` are missing or empty, and a configured `VERWALINO_DATA_DIR`
  exists and has no comma in its path (a comma ends the `--mount` option Docker is given). Both volumes exist
  (a volume of only one kind is refused: database and documents move together).
- Free disk space of about twice the size of the data: the copy in the data directory and the backup in `backups/`.

**The command.** `bash scripts/self-host.sh move-data` takes no options. It holds the installer lock and
runs, in this order:

1. Checks that change nothing. It refuses a data directory whose `postgres/` or `documents/` is not empty
   or not readable (a `.move-data` directory of an earlier run does not count), a missing configured data
   directory or one with a comma in its path, a missing or ambiguous volume, a database container that does
   not exist or does not use the volume, and a running container of someone else (not of the project
   `verwalino`) on either volume.
2. Backup, while the installation runs: an ordinary archive in `backups/` that [`restore`](#portable-backup-and-restore)
   accepts. The database is dumped from the installation's own database container (started again if it is
   stopped, never recreated) and the documents are read from the named volume, mounted read-only.
   A volume with symbolic links or special files among the documents stops the move here, as it stops `backup`.
   Before the dump the command reads PostgreSQL's system identifier from that container
   (`SELECT system_identifier FROM pg_control_system()`); a database that cannot answer refuses the move here.
3. Stop: every container of the project that mounts one of the volumes (app, workers, database). A container
   that still runs on a volume afterwards, whoever it belongs to, stops the move.
4. Copy of both volumes, mounted read-only, into the staging directory `<data>/.move-data` (`postgres` and
   `documents` below it), in a container of the installation's image without network: numeric owner and
   group where supported (the database files belong to 70, the documents to 10001), modes, times and links. A leftover
   `<data>/.move-data` of an earlier crashed run is the command's own unverified copy: it is removed first, and
   the command says so in one line. Before copying, the command tests whether the staging directory retains a change
   to numeric owner and group.
5. Verification before the start: every entry of both volumes and of its copy agrees in path, type, size,
   mode, SHA-256 (files) and link target, plus owner and group where supported. When the filesystem drops ownership,
   as can happen with Docker on macOS, the installer reports that it skips comparing owner and group.
6. Placement, in a container as root (a host user cannot rename the directory of PostgreSQL, uid 70, mode 0700):
   both target directories are looked at once more and must still be empty, then `documents/` and last
   `postgres/` are each renamed onto the empty target directory, and the empty staging directory is removed.
   Until the last rename `postgres/` is empty, so `start` keeps refusing.
7. Start, exactly as `start` does it (pull or build, migrate to the release target, app, workers, proxy), and a
   final check: the schema head is not older than the one of the backup (the start may have migrated further), the
   database that answers has the system identifier read in step 2, which proves that the moved database runs and not
   a new, empty one, and the app is ready.

The command then prints the data directory, the backup file and the volumes that still exist.
**Downtime** runs from step 3 to the end of step 7: the copy and the verification read every byte once, so
plan for the time a copy of the data takes. Writes between the backup and the stop are in the data directory
and not in the backup.

**If it fails.** Before the stop nothing changed (a database container started for the dump is stopped
again). After the stop and before the copy is in place, a failed or interrupted step (error, Ctrl-C, closed
terminal) removes the staging directory and nothing else: `postgres/` and `documents/` are never emptied by
the command and stay empty, the installation stays stopped, the volumes are untouched, and the message names
the backup. Repeat `move-data` after fixing the cause, or go back as below. If removing the staging directory
fails the message says so, and the next run removes it. After the copy is in place the data stays in the data
directory whatever the start or the final check says; fix the cause and run `start`.

**After a crash.** A killed installer (SIGKILL, power loss) runs no clean-up and leaves its lock; verify that no
installer is active before removing the empty `<config>.lock` directory (see
[Portable Docker first installation](#portable-docker-first-installation)). The volumes are untouched in every
state, and `start` still refuses while `postgres/` is empty, so a half-finished move never starts an empty
database. Two states are possible:

- `<data>/.move-data` exists and `postgres/` and `documents/` are empty: nothing was placed. Run `move-data` again;
  it removes the staging directory, says so, and starts over.
- `documents/` holds files and `postgres/` is empty (a crash between the two renames; the unplaced copy of the
  database is `<data>/.move-data/postgres`): `move-data` refuses, because `documents/` is not empty, and so does
  `start`. Nothing is lost, because the volumes hold everything: empty `documents/` (its files belong to uid
  10001, so this needs root) and run `move-data` again.

**The way back.** The named volumes are never written or removed. Stop the installation, put the installer and
Compose file of the previous release back and run its `start`: the old containers run on the old volumes again.
Whatever was written after the move exists only in the data directory; keep it (and a fresh `backup`) before
deciding to go back.

**Removing the old volumes.** The installer never does it; it is your decision, after the installation has run on
the data directory long enough, `doctor` reports no blocker and a fresh `backup` of the moved installation exists.
Remove exactly the volumes the command printed, once no container references them (also a stopped one, which
`docker ps -a --filter volume=verwalino_pgdata` and `--filter volume=verwalino_documents` list; `start` recreates
the database, app and worker, and a stopped inbox-worker is recreated by its next start or removed with `docker rm`):

```bash
docker volume rm verwalino_pgdata verwalino_documents
```

This cannot be undone. The [install matrix](#install-matrix) runs the move on a clean Docker context and compares
the row count of every table and the SHA-256 of every document before and after.

### Ausgehende Mail

Outbound mail is optional. After `init`, add these keys to the existing private
`.env.selfhost` (placeholder values only; never commit credentials):

```dotenv
HV_SMTP_HOST=smtp.example.invalid
HV_SMTP_PORT=587
HV_SMTP_FROM=verwaltung@example.invalid
HV_SMTP_SECURITY=starttls
HV_SMTP_USERNAME=replace-with-smtp-user
HV_SMTP_PASSWORD=replace-with-smtp-password
HV_SMTP_TIMEOUT_SECONDS=15
```

Set `HV_SMTP_HOST` and `HV_SMTP_FROM` together, or leave both absent/empty to
disable mail. Leading and trailing whitespace is trimmed from host and sender;
whitespace-only values are refused. Authentication is optional; set `HV_SMTP_USERNAME` and
`HV_SMTP_PASSWORD` together or leave both absent/empty. Only `starttls` and `tls`
are allowed; the installer refuses `plain`. Port must be an integer from 1 to
65535, timeout from 1 to 60 seconds. Absent/empty port, security and timeout use
the portable Compose defaults: 587, `starttls`, 15 seconds. Values are literal,
unquoted single-line text; the installer does not evaluate shell expressions.
No `HV_SMTP_*` value may contain `$` because Compose interpolates the env file;
the installer refuses such values without printing them.
Caller-exported SMTP values are ignored; edit the private file instead.

With SMTP configured, “Passwort vergessen?” and e-mail invitations are offered
(`/api/meta` reports `mail_available: true`), and the mailed links open the right page
of this installation. Links use `https://<domain>` after `init --https DOMAIN` or
`init --proxy DOMAIN`. In local mode they use `http://127.0.0.1:<port>`, reachable only
on the machine that runs the installation (see
[Password recovery configuration](#password-recovery-configuration)). No key is needed for
this; `start` passes the origin to the app.

Keep the file at mode 0600 or 0400 and retain the original generated secrets.
Run `bash scripts/self-host.sh start` to apply changes; no re-init is needed.
Invalid mail settings are refused before any service is stopped or started;
`stop` and `status` also refuse invalid mail settings until they are corrected.
`doctor` prints `Mail: aus` or `Mail: konfiguriert (host:port, security)` for valid
settings, without contacting SMTP or showing credentials. This reports
configuration, not delivery. The installer does not print expanded Compose
configuration or include the SMTP password in its fingerprint or diagnostics.
Back up the private config separately from portable backup archives.

For the hosted follow-up, place real SMTP values in the server's `.env.selfhost`
and use `noreply@verwalino.de` as the sender.

Configure SPF, DKIM and DMARC for the sender domain with your mail provider;
SMTP acceptance does not prove delivery. See [document SMTP](#optional-document-smtp-t47-no-deployment-authorization)
for the application's mail behavior and local synthetic testing limits.

### Changing the proxy subnet

The proxy subnet (`VERWALINO_PROXY_SUBNET`, default `172.30.97.0/28`) is the range of
the dedicated Docker network `verwalino_proxy`. The app trusts forwarded headers
from this subnet, including [traffic through the published loopback port](#login-lockout-and-proxy-trust)
in every mode. Docker refuses to create that network when another network already
holds an overlapping range, and `start` finds out only after the migration, with
`Pool overlaps with other one on this address space`. `doctor` compares the range with
every other Docker network first and reports `FEHLER Proxy-Subnetz` with the name and
range of the overlapping network.

`init --proxy-subnet` applies only when `init` writes a new configuration, and `init`
never changes an existing one. Every other command reads the key `VERWALINO_PROXY_SUBNET`
from the private configuration (`.env.selfhost`), so a new range for an existing
installation is a one-line edit of that file (keep its mode 0600). Choose an
aligned private IPv4 /24 through /28 inside `10.0.0.0/8`, `172.16.0.0/12` or
`192.168.0.0/16` that no Docker network, VPN or route of the host uses, for example
`192.168.240.0/28`. The ranges Docker holds:

```bash
docker network ls -q | xargs docker network inspect --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}'
```

**The installation has never been started** (Docker has no `verwalino_proxy` network yet):

1. Set `VERWALINO_PROXY_SUBNET` in `.env.selfhost` to the free range.
2. Run `bash scripts/self-host.sh doctor`; it no longer reports `FEHLER Proxy-Subnetz`.
3. Run `bash scripts/self-host.sh start`.

**The installation has been started before** (the network `verwalino_proxy` exists with
the range it was created with; `doctor` leaves that network out of the comparison, so it
does not notice that the key and the existing network differ):

1. Run `bash scripts/self-host.sh stop`, so that no container uses the network.
2. Set `VERWALINO_PROXY_SUBNET` in `.env.selfhost` to the free range.
3. Run `bash scripts/self-host.sh doctor`. It compares the range with every Docker
   network except `verwalino_proxy`, including the installation's other networks
   (`verwalino_backend`, `verwalino_egress`). When it reports `FEHLER Proxy-Subnetz`,
   repeat step 2 with another range and run `doctor` again. `WARN Proxy-Subnetz` means
   that Docker's networks could not be read or the configuration is invalid, so nothing
   was compared: check that the Docker daemon is reachable and that `doctor` reports no
   `FEHLER Einstellungen`, then run `doctor` again. Go on only after `OK Proxy-Subnetz`.
   The installation stays stopped meanwhile.
4. Remove the old network with `docker network rm verwalino_proxy`, so that `start`
   creates it with the new range. Compose 5.5.0 also replaces a network whose range
   changed by itself; older releases down to the supported 2.24 were not tested for that,
   and removing the network first works either way.
5. Run `bash scripts/self-host.sh start`.
6. `docker network inspect verwalino_proxy --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'`
   prints the new range and the app answers at the URL `start` printed.

These steps were run in local mode with Docker 29.8.2 and Compose 5.5.0; `start`
recreated the app container on the new network. They were not run in HTTPS mode.

None of these steps touches the database, documents or certificate volumes. The range
is part of the configuration fingerprint, so restoring a backup made before the change
asks for the usual confirmation.

### Portable troubleshooting: start with doctor

Run `bash scripts/self-host.sh doctor` first when installation or startup fails.
It attempts every independent check, prints one German finding and a concrete
next step per check, and ends with counts of `OK`, `WARN` and `FEHLER`.
Exit **1** means at least one blocker (`FEHLER`); exit **0** means no blocker
was detected, including runs with warnings. An unavailable dependent check is
reported explicitly; a warning is not proof that the installation works.

| Check | `FEHLER` (blocker) | `WARN` / next step |
| --- | --- | --- |
| Docker and Compose | Docker missing, daemon unreachable, engine below 24 or version unknown, Compose below 2.24 or version unknown | Install/update Docker and the Compose plugin; versions 2.24 and later, including 5.x, are supported. Check daemon access and Docker context |
| Private configuration | Missing, symlink, unsafe filename, mode other than 0600/0400, incomplete or invalid keys/settings/secrets | Restore the original `.env.selfhost`; `chmod 600` it. Existing database credentials must not be regenerated |
| Port occupancy | Foreign listener on the configured HTTP port, or on 80/443 in HTTPS mode | Install `ss`, `lsof` or `nc` when inspection is unavailable; identify conflicting services before changing their listeners |
| Free disk | Less than **2 GiB** available | Less than **10 GiB**: free space before backups/updates. Both thresholds use binary GiB (1,048,576 KiB); exactly 2 GiB warns, exactly 10 GiB passes |
| Containers (`db`, `app`, HTTPS `caddy`) | Restarting, unhealthy, dead or paused | A container missing while another exists, exited, starting, missing healthcheck or status unavailable: use the printed `start` and scoped `logs` commands. None exists yet: `OK Installation`, see below |
| Proxy subnet | An IPv4 range of another Docker network overlaps `VERWALINO_PROXY_SUBNET`; the installation's own `proxy` network is not compared | Docker's networks or the subnet cannot be read: compare `docker network ls` ranges by hand. A change of range: [Changing the proxy subnet](#changing-the-proxy-subnet) |
| Migration state | Database revision newer than the configured image's release target | Behind: back up, then `start` migrates. Empty/missing version table: not initialized yet, run `start`. Unknown/ambiguous/query failure or unavailable image target: inspect config/image/logs |
| First organization | — | Count zero: open `/setup` in a browser with the setup token printed by `start`. Run `start` again for a new token. The CLI alternative is `bash scripts/self-host.sh admin --org NAME --email EMAIL`. An unreadable database/count also warns |
| HTTPS domain and DNS | Invalid domain or no A/AAAA records | Missing DNS tools, unknown public host address or any address mismatch: compare A/AAAA and the public destination manually; proxies, NAT/elastic IPs and `/etc/hosts` can explain a mismatch. Check for stale AAAA records |
| HTTPS local reachability | — | Cannot connect to 127.0.0.1:80/443 or `nc` unavailable: start Caddy, check port publishing and firewall |
| Proxy mode public address | — | If `https://DOMAIN/api/health/live` does not answer or lacks `Strict-Transport-Security`, `Content-Security-Policy` or `X-Content-Type-Options`, check the [reverse proxy settings](#behind-your-own-reverse-proxy) |
| HTTPS certificate | — | Caddy stopped, domain certificate absent/unreadable in `/data/caddy/certificates`, OpenSSL unavailable, TLS probe fails, invalid certificate or expiry within **14 days**: inspect Caddy logs, DNS and renewal access |

Before the first `start`, and after the containers were removed (`docker compose down`), no
container exists. When Compose answers and none of the checked
containers exists, doctor prints the single line `OK Installation: Keine Container vorhanden …`
instead of a warning per container and the `Migration` and `Organisation` lines, and in HTTPS
mode it leaves out `Erreichbarkeit`, `Zertifikat` and `Zertifikatslaufzeit`, which need a running
Caddy. In proxy mode it skips the public health request. Disk, ports, proxy subnet
and, in HTTPS mode, domain and DNS are still checked. A container
that exists, even a stopped one, or a status that cannot be read keeps every finding above.

Disk is measured with `df -Pk` at both the checkout and Docker's reported data
root (`docker info -f '{{.DockerRootDir}}'`). An inaccessible Docker data root
(common with Docker Desktop or a remote context) warns: inspect the Docker host
or VM disk separately. Allow additional room for complete backup/restore copies.
Port checks try `ss`, `lsof`, then `nc`. An existing listener is accepted as owned
only when the running service belongs to this checkout's Compose file and
publishes the expected port. HTTPS mode checks ports 80/443. Local and proxy
modes check the configured `VERWALINO_PORT`.

The proxy subnet check reads Docker's networks with one `docker network ls -q` and one
`docker network inspect` and compares IPv4 ranges. It identifies the installation's own
network by its Compose labels (project `verwalino`, network `proxy`), not by its name.
Host routes, VPNs and IPv6 ranges are not compared.

DNS uses `getent` (A/AAAA), `dig`, or `host`, in that availability order. Public
host addresses come from `ip` or `ifconfig`; private/NAT addresses cannot prove
the public destination. The TLS probe uses SNI for `VERWALINO_DOMAIN` against
127.0.0.1:443 and bounds the handshake to eight seconds. These are local checks;
verify Internet reachability, firewall/NAT forwarding and browser trust from
another host as well.

Doctor does not repair settings, migrate, bootstrap users, build/pull images or
start/stop the stack. Database queries and Caddy certificate listing require
running services. Comparing migration revisions runs
`from app.deployment import TARGET; print(TARGET)` in a temporary container from
the configured local image, with Python as its entrypoint. The probe uses a
non-root user and a read-only filesystem, mounts no volumes, adds no capabilities
and has no network access. Missing or unreadable release-target metadata warns.
Docker diagnostics use the current
Docker context, which must refer to the same host as the checkout/port checks
for those checks to describe one machine. After following a finding's next
step, rerun doctor; use `status` and the printed `logs` commands for detail.

### Portable backup and restore

```bash
bash scripts/self-host.sh backup --out /private/backups
# Without --out, the private output directory is <checkout>/backups/.
bash scripts/self-host.sh stop
bash scripts/self-host.sh restore /private/backups/verwalino-backup-20261030T120000Z.tar
bash scripts/self-host.sh start
```

An installation made by `install.sh` from a release up to v0.5.0 needs its script or a workaround
first: see [Installations made with a release up to v0.5.0](#installations-made-with-a-release-up-to-v050).

`backup` works with the app and database running. It writes one private (0600)
`verwalino-backup-YYYYMMDDTHHMMSSZ.tar`, prints its absolute path and size in
bytes, and never overwrites a same-named archive. Backup and restore use the
PostgreSQL and document paths selected by the private configuration. Before
restoring, verify these paths point to the intended installation. The archive
format stays the same, and `VERWALINO_DATA_DIR` is excluded from the fingerprint.
Its three members are:

- `db.dump`: a consistent PostgreSQL custom-format snapshot (`pg_dump -Fc`),
  executed inside this installation's `db` container as `app_migrator`.
- `documents.tar.gz`: the contents of the bound documents directory copied **after** the database dump.
  A one-shot app-image helper (`python -m app.selfhost_backup`, run from the image,
  not from a file of the installation directory) overrides the web entrypoint,
  starts no dependent services, and uses the existing document mount. Concurrent
  uploads can add later files; deletions between the dump and the documents copy
  can leave restored database rows pointing at missing files. Run backup when no
  one uploads or deletes documents. For a cold backup, stop the app first, then
  start **only db** for the dump, leaving app/migration/bootstrap stopped. This
  is not an atomic database/filesystem snapshot.
- `manifest.json`: `format` (`verwalino-selfhost`), `format_version` (1),
  `schema_head` (queried from `alembic_version` during backup), `app_image`
  (configured image reference, including a digest when selected), `created_at`
  (UTC), and `config_fingerprint`. The latter is SHA-256 over the five ordered
  `KEY=value\n` settings `VERWALINO_MODE`, `VERWALINO_DOMAIN`, `VERWALINO_PORT`,
  `VERWALINO_IMAGE`, `VERWALINO_PROXY_SUBNET`.

The helper runs as root with only `CHOWN` and `DAC_OVERRIDE` added to the app's
otherwise dropped capabilities, so it can access the private staging bind and
restore app-owned files (UID/GID 10001). It uses the app image's Python; host
Python is not required. If the helper confirms that the image lacks the
archive module, it prints
`Dieses Image unterstützt noch keine Backups. Aktualisieren Sie zuerst das Image.`
If the module exists but cannot import the document helpers, the image's Python
module prints `image predates backup support; update the image first`. If
rootless Docker or user-namespace remapping prevents host ownership changes, the
helper warns; publication copies the archive privately if hard-linking is refused. The archive contains application data, including account
and session data; protect it accordingly. Installation passwords, session signing
secret and the private configuration file are **not** included. Neither are
PostgreSQL roles/passwords, container images, Caddy state/certificates or external
services. Keep the original `.env.selfhost` separately in a private encrypted
backup; init must not regenerate credentials for an existing installation.
Retain the reviewed checkout and the selected image, especially a mutable local
build, so recovery has the required application and PostgreSQL tools.
The default `<checkout>/backups/` directory is created with mode 0700. Git ignores
`backups/`, `verwalino-backup-*.tar` and `.verwalino-backup.*`; output directly in
the checkout root is refused. New custom output directories use mode 0700;
existing directories keep their permissions.

`restore FILE [--yes]` checks the private config and acquires the installer lock,
then refuses running, restarting or paused app/migration/bootstrap containers
with the `stop` command.
It copies the input to private staging, requires all three regular archive members,
checks the manifest marker and format version, and refuses a schema newer than
the selected image's `app.deployment.TARGET`, read inside the helper container,
naming both: „Das Backup hat den Datenbankstand 0256, das gewählte Image reicht nur bis 0255.
Stellen Sie es mit einem Image wieder her, das mindestens den Datenbankstand 0256 hat.“
Unknown/ambiguous heads,
unsafe document paths, links, special files and invalid document archives are
refused before the database starts. An older numeric schema head is allowed;
`start` performs subsequent migrations. This portable restore check does not
change the narrower `SUPPORTED` set used by the read-only deployment checks
and upgrade rehearsals.

A different configuration fingerprint emits a warning. Restore then asks you to
type `restore`; `--yes` explicitly skips that prompt for automation. It starts
**only db**, checks the dump's table of contents with `pg_restore --list`, creates
`hausverwaltung_restore` with `createdb -T template0`, and imports via
`pg_restore -U app_migrator -d hausverwaltung_restore --exit-on-error
--single-transaction`. It queries that database's own `alembic_version` and
requires exactly the manifest head. It then extracts, verifies and sets ownership
of staged documents in the bound documents directory, before changing the old database
or document contents. Allow free space for both databases and both document copies.
An existing `hausverwaltung_restore` or `hausverwaltung_previous` is refused;
inspect it and recover the intended live database before removing any leftover.
Restore also refuses any `.restore-*` directory in the bound documents directory before
creating the scratch database. Verify the live data, then remove the named
directory, then retry; it may contain the only retained copy of previous documents.
Before cutover, failures remove the scratch database and staged documents and
leave old data untouched; all failures attempt to stop db and leave the app stopped.

After staging succeeds, cutover renames `hausverwaltung` to
`hausverwaltung_previous` (skipped if no live database exists) and
`hausverwaltung_restore` to `hausverwaltung`, moves
old document entries into `.restore-<id>/previous/` and staged entries into place
in the same directory, then drops the previous database and deletes the previous
documents only after the swap succeeds.
If no live database existed, there is no previous database to drop.
Failures before that drop attempt to rename the old database and move previous
documents back, retain staged documents in `.restore-<id>/documents/`, and report
the remaining database names and document directories with manual recovery SQL
and move instructions if rollback fails; keep the app stopped until recovery is verified.
If interruption happens after the previous database was dropped but before
document cleanup, the restored database and documents remain live. Verify them,
manually remove the retained `.restore-<id>` directory (including `previous/`)
from the documents directory, then run `bash scripts/self-host.sh start`.
Do not run the rollback SQL in this state. Avoid backups until the retained
directory is removed because it is included in document archives.
When no live database existed initially, an incomplete document swap rolls back
to that absent-live state and retains the restored database as
`hausverwaltung_restore`; a completed swap keeps the restored data live and
requires the same directory cleanup and `start` if interrupted during cleanup.
After success, db stops and the printed `start` command starts the restored installation.
Use only trusted archives: PostgreSQL restoration executes SQL from the dump.

Back up at least daily while the installation is in use and before a reviewed
upgrade or destructive maintenance. Copy completed archives to a separate,
access-controlled encrypted disk or another host; the local output directory
alone is not disaster recovery. Off-site transfer, scheduling, retention and
unattended updates are operator responsibilities. Periodically test recovery on
a separate authorized installation with the original private config. Contract
tests and a real PostgreSQL dump/archive/scratch-database restore round trip cover
format and command behavior; a complete running self-host installation restore
has not yet been accepted.
Run the opt-in rehearsal with `make test-selfhost-format`: it sets
`VERWALINO_FORMAT_TEST=1`, acquires `/tmp/verwalino-testdb.lock` itself and uses
only its own freshly created, initially empty source and restore databases in
`infra-postgres-1` at `127.0.0.1:55432`. The separate `--noconftest` process
excludes the normal migration, seeding and application-engine fixtures. Format
mode is refused by the regular test session before fixtures; the scratch harness
rejects connections and dump/restore commands for any database it did not create.
The source receives the released migrations and synthetic records; both owned
databases are dropped on exit. The shared database is neither reset nor seeded.
Ordinary test runs skip it with a reason; it also skips when Docker is missing.

The portable stack starts the declaration worker with no configured AI credentials. Administrators enable declaration import and Q&A per organization in Einstellungen. SMTP stays disabled by default. The declaration worker also processes invoices, after the organization's own opt-in
([invoice processing in the portable stack](#invoice-processing-in-the-portable-stack)), and runs the reading and extraction stage of
the inbox. The optional [inbox worker](#inbox-worker) inspects
intake documents locally and requires scanner signatures; it reaches no provider and reads no document with a model. The T10 worker is configured in the local production Compose file. The
native arm64 installation from a release's digest,
complete clean-host setup/login/restart and real domain/TLS acceptance still
need operator checks; do not treat the mock installer tests as
proof of those behaviors. Run the portable tests without Docker using
`cd backend && uv run python ../scripts/test-self-host.py`; the backend CI job
runs these before pytest. Real Caddyfile validation and the complete portable
stack smoke test require a separately authorized clean Docker host. Unattended update
automation remains outstanding; this is not yet a general production release.

#### Installations made with a release up to v0.5.0

In an installation made by the `install.sh` of any release from v0.1.0 to v0.5.0,
`backup`, `update` and `restore` do not work. The `scripts/self-host.sh` of these
releases reads `backend/app/selfhost_backup.py` from the installation directory, and
no release ships that file. In these releases `backup` ends with
`Could not copy backup for publication.` and writes no archive; `restore` ends with
`Cannot read the image release target.` before it changes anything; `update` stops
the app and then fails at its automatic
backup, leaving configuration and data unchanged and the app stopped until
`bash scripts/self-host.sh start`. Do not run `update` before the script is replaced
or the workaround below is in place. Later releases run `python -m app.selfhost_backup`
from the app image instead, so the archive code always matches the image; the image
of every release up to v0.5.0 already contains that module, so no image change is
needed.

`update` does not replace `scripts/self-host.sh` itself. What to do depends on the
release the installation was made from:

- **v0.4.0 and v0.5.0:** their Compose file defines every service the fixed script
  addresses. Take `self-host.sh`, `SHA256SUMS` and `SHA256SUMS.sigstore.json` from a
  release whose notes say it carries the fix, verify the signature of `SHA256SUMS` as in
  [Release assets and manual verification](#release-assets-and-manual-verification),
  check the script against it, and replace the installed copy:

  ```bash
  # On macOS, replace sha256sum -c with shasum -a 256 -c.
  grep '  self-host.sh$' SHA256SUMS | sha256sum -c - &&
  install -m 755 self-host.sh /path/to/verwalino/scripts/self-host.sh
  ```

- **v0.1.0 to v0.3.0:** do not replace the script alone. The Compose file of these
  releases has no `declaration-worker` service, which the fixed script names in
  `start`, `restore` and `update`, so those commands would fail. Use the workaround
  below. Replacing the Compose file as well is not covered here: it also sets the
  environment of the running app, which differs between releases.

The workaround, for every installation of these releases until the script is replaced:
copy `/app/app/selfhost_backup.py` out of the image the installation runs to
`backend/app/selfhost_backup.py` in the installation directory. The script of these
releases then works.

### Portable update and recovery

Review the release and checkout first. For published images, **run `cosign verify`
against the exact digest before `update`**, checking the trusted publisher's
certificate identity and OIDC issuer. Digest pinning in the installer does not
verify signatures or publisher identity. Pause external writers before confirming
the update and keep them paused until the final diagnostics are accepted.
The installer stops app writes and uploads before taking its backup.
The update and its rollback use the same [portable data directory](#portable-data-directory).
An installation made by `install.sh` from a release up to v0.5.0 must not run `update`
first: see [Installations made with a release up to v0.5.0](#installations-made-with-a-release-up-to-v050).

```bash
bash scripts/self-host.sh update --image registry.example.org/verwalino@sha256:<64-hex-digest>
# For a configuration using verwalino:local, rebuild the reviewed checkout:
bash scripts/self-host.sh update
# --yes skips the "update" confirmation, including consent to snapshot recovery.
```

The command holds the existing installer lock throughout. It validates the
private configuration and runs `doctor`, refusing any FEHLER before pulling.
It pulls only `app` using a private temporary env file, leaving the original
configuration untouched. Local builds use a temporary `verwalino:update-*` image
tag, retaining the previous local image under a printed image ID and a
`verwalino:rollback-*` tag. After successful image/schema acceptance, temporary
update tags are removed. When replacing a local image, older rollback tags are
also removed, keeping the current rollback tag. A tag still used by a stopped
container can remain: cleanup failure warns and continues to the final `doctor`.
Failed updates retain tags for recovery; no image prune is run.
A digest installation requires an explicit `--image`; selecting its current
digest probes health if app is running and reports a no-op; with app stopped it
skips the current image's health probe and tells you to run `start`.
Local updates always rebuild. If the current app is restarting or unhealthy,
run `bash scripts/self-host.sh stop`, then `update` to replace the broken image.
Update can start from a stopped stack: it starts db before reading its schema
and backing up, and starts Caddy again in HTTPS mode after app is ready.
The new image's release target must not be older than the database revision.

Before stopping app, update refuses any `hausverwaltung_previous` or
`hausverwaltung_restore` database or `.restore-*` document directory left by an
earlier restore. Verify the retained data and follow the restore recovery
instructions before retrying.
Next it stops app, declaration worker, migration/bootstrap jobs and any existing inbox worker, verifies
all writers are stopped, then runs
`backup` into `<checkout>/backups/`, printing and retaining the archive.
**Downtime starts before the backup**, covering both the database dump and document
copy. PostgreSQL stays running. The optional inbox worker remains stopped after
update or recovery; restart it only after checking app readiness.
It atomically replaces only the config's image line, preserving its mode (0600
or 0400), runs the same one-shot migration as `start`, and starts app with a
120-second readiness bound.
It also probes `/api/health/live` and `/api/health/ready` inside app, with an
eight-second outer bound, and checks the measured schema against the image
target. Success prints old/new images, measured migration revisions and the
retained archive path, then runs `doctor` again. Caddy is left running.

From the switch onward, Docker output and the final update or recovery outcome
are appended to a private `<config-directory>/logs/update-<timestamp>.<id>.log`
(directory mode 0700, file mode 0600). The command prints its log path before the
switch and relays the recorded output after completion. A closed output pipe
(for example, a disconnected SSH session running `update ... 2>&1 | tee log`)
cannot terminate Docker steps during recovery; the outcome remains in the log.
You may run `update` under `tmux` or `screen`, but neither is required.

Any failure or handled interruption (including HUP on a terminal/SSH disconnect)
from config switching through migration,
startup, health and schema verification triggers recovery: stop and verify
writers, atomically restore the previous image setting, retag the retained local
image if needed, then call the existing `restore FILE --yes` path on that exact
backup, reusing update's installation lock. Restore stages a scratch database
and documents, renames the half-migrated database to `hausverwaltung_previous`,
renames the scratch database into place, and moves old documents into
`.restore-<id>/previous` before installing the staged documents. Only after the
document swap finishes does it drop `hausverwaltung_previous` and discard the
previous documents. A cutover failure calls `recover_restore()` to rename the
previous database back and move the previous documents back, retaining staged
data for inspection and reporting the exact state. After restore succeeds,
update starts db and the previous app and runs the same health probes. A successful recovery prints
`Zurückgesetzt auf <previous image>, Daten aus <archive>` and still exits nonzero.
No Alembic downgrade is run. The archive is kept after success and failure;
choose archive retention/off-site storage yourself. Local image tags follow the
cleanup rule above.

This is recovery to a snapshot: app writers stay stopped throughout the database
dump and document copy, closing the former gap between backup and writer stop.
External writers must remain paused for a consistent recovery point. Writes
after the new app starts but before a failure is detected are lost on recovery.
The standalone online `backup` command still has its documented consistency limits. Recovery
also needs enough disk for staging, the original secrets, working Docker/storage
and an available previous image. Power loss or SIGKILL cannot run shell recovery;
an interruption during recovery can require the manual procedure below.
Downgrades across migrations and unattended updates remain out of scope.

Failures before config switching (doctor, pull/build, backup or writer stop)
do not restore data. They leave the original config selected and report nonzero;
a failed stop or backup may leave app stopped, so inspect status before restarting
it. A handled interruption before switching finishes stopping app, then reports
that config/data are unchanged and app is stopped; run `start` to resume the
original version. If Docker cannot confirm the stop, it asks you to inspect
status before restarting.
Final doctor blockers after accepted health/schema checks report nonzero and
require inspection; they do not discard data from the successfully updated app.

If recovery fails, the installer prints the failed stage, configured image,
observed app/db container states, restore diagnostics and concrete commands.
It attempts to leave app stopped and keeps the backup. Handled failures release
the installation lock and remove the temporary update directory, including its
full config copy; any cleanup failure reports the retained private path.
Manual recovery:

1. Keep users/external writers paused. Run `self-host.sh stop` and inspect the
   reported container states. Preserve failed data separately if later writes
   must be reconciled. Do not delete volumes or run a migration downgrade.
2. Select the printed previous image by changing only `VERWALINO_IMAGE` in a
   private temporary copy of the original `.env.selfhost`, preserve its mode
   (0600 or 0400) on that copy
   and atomically `mv` it over the original. Keep every secret and other setting.
   For a local build, first run the printed `docker image tag <retained-ID>
   verwalino:local` command; do not rebuild the newer checkout for recovery.
3. Follow any scratch-database/document cutover instructions from
   [backup and restore](#portable-backup-and-restore). If a lock remains after a
   terminated process, verify no installer is active before removing its empty
   `<config>.lock` directory. Run the printed
   `VERWALINO_CONFIG=... bash scripts/self-host.sh restore <archive> --yes`.
   Do not start if restore fails; its detailed state distinguishes a failure
   before cutover, a rename-back recovery, a failed recovery with retained
   `_previous`/scratch databases and documents, and a completed swap whose
   previous database was already dropped. Verify the data before removing
   retained `.restore-*` directories or databases and retrying the archive.
4. Only after restore succeeds, run the printed `env ... docker compose ... up
   -d --no-build --pull never --wait --wait-timeout 120 db app` command. It clears
   caller config/profile overrides, supplies the derived host/cookie settings
   and starts the retained runtime without building, pulling or migrating.
   In HTTPS mode the printed command also includes `--profile https` and starts
   `caddy`, which step 1 stopped, alongside `db app`.
   Do not use `start` from the newer checkout: local mode would rebuild and
   replace the recovered image. Run `doctor`, check both health endpoints,
   verify records and referenced originals, then resume writes. Keep the archive.

Fake-Docker contracts verify command order, image/config selection and failure
recovery. A real N-1 → N run preserving records and originals remains acceptance
work on the clean host in #6; these contracts do not prove it.

### Published image verification

The [release workflow](.github/workflows/release-image.yaml) runs on a pushed
stable tag such as `v1.2.3` and publishes only `v1.2.3` and `v1.2` tags.
Tags can move; installation uses the immutable
**multi-platform index digest**. BuildKit attaches maximum-mode provenance
and SBOM attestations for both platforms. Cosign signs the enclosing index
with GitHub Actions OIDC; no stored signing key is used. There is no additional
GitHub provenance attestation: BuildKit already supplies provenance.
The static frontend and its lint/tests build on the builder's native platform
to avoid test failures under emulation; Python dependencies and runtime checks
build separately for each target architecture. Base-image digests stay pinned.

After a successful [Release image run](https://github.com/itskeKs/verwalino/actions/workflows/release-image.yaml),
copy `ghcr.io/itskeks/verwalino@sha256:...` from its job summary. Alternatively,
inspect the release tag and copy the top-level `Digest` (not a platform's digest):

```bash
image=ghcr.io/itskeks/verwalino
tag=v1.2.3  # Example; choose a successfully published release.
docker buildx imagetools inspect "$image:$tag"
digest='sha256:<64-hex-digest>'  # Replace with the index digest from that run.
```

Install [cosign](https://docs.sigstore.dev/cosign/system_config/installation/)
and verify the digest against this repository's release workflow and the
chosen tag. Both the certificate identity and issuer must match:

```bash
tag_pattern="${tag//./[.]}"
cosign verify \
  --certificate-identity-regexp "^https://github[.]com/itskeKs/verwalino/[.]github/workflows/release-image[.]yaml@refs/tags/${tag_pattern}$" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "$image@$digest"
```

Proceed only after verification succeeds. Use that same digest with
`bash scripts/self-host.sh init --image "$image@$digest"`, then the `start`
and `admin` commands above. `scripts/self-host.sh` refuses remote image tags;
that helper does not resolve tags or verify signatures for you. `vX.Y` is a
discovery alias, not an automatic update mechanism.

On a **native 64-bit arm64** host (Apple Silicon or a 64-bit Raspberry Pi OS),
run the same signature verification, then check the selected image:

```bash
uname -m  # arm64 or aarch64; an emulated run is not native install acceptance.
docker buildx imagetools inspect "$image@$digest"  # Must include linux/arm64.
docker pull --platform linux/arm64 "$image@$digest"
docker image inspect "$image@$digest" --format '{{.Os}}/{{.Architecture}}'
```

Expect `linux/arm64`. On a clean host, initialize with that digest, start,
create the admin, open the local URL and sign in. Check
`curl --fail http://127.0.0.1:18080/api/health/ready`, then `stop`, `start` and
sign in again to confirm persistence. Record the host, release digest and result
in the PR. A local cross-platform build alone does not prove installation.

Raspberry Pi OS (Debian 13 on the accepted host) passes `cgroup_disable=memory` to
its kernel. Docker then has no memory limits: `docker info` warns "No memory limit
support", Compose prints "Your kernel does not support memory limit capabilities or
the cgroup is not mounted. Limitation discarded." whenever it creates a container,
and the containers' `mem_limit` values (768 MiB for the app) do not apply. The
installation works. The limits apply only once the kernel runs with the memory
cgroup enabled; that was not tried on the accepted host.

### Maintainer release checklist

1. Choose `X.Y.Z`, bump the application versions in `backend/pyproject.toml`
   and `frontend/package.json` with their lockfiles, and review/merge the release
   changes after `make test` and `make lint` pass.
2. Before `deploy-server.sh vX.Y.Z` runs (the hosted deploy workflow starts it after the
   tag's `Release image` run succeeds): the [Deploy hosted server](.github/workflows/deploy.yaml)
   workflow is enabled and the forced-command deploy key points at the committed `scripts/deploy-server.sh`.
3. Create and push the reviewed `vX.Y.Z` tag. The `Release image` workflow builds,
   publishes and signs both platforms. Only stable `vX.Y.Z` tags are accepted.
   The workflow refuses any tag whose commit is not on `main`.
   For a manual rehearsal/retry after the workflow exists on the default branch,
   set `tag` to that existing release tag and run
   `gh workflow run release-image.yaml -R itskeKs/verwalino --ref "$tag" -f tag="$tag"`.
   The workflow ref and input must match. **This publishes too** and updates
   the `vX.Y.Z` and `vX.Y` tags for the selected version.
   Release runs are serialised; a tag whose run was skipped while another release
   was pending must be re-dispatched.
4. Check the workflow succeeded, make the GHCR package public for anonymous
   pulls if necessary, and inspect both platforms, provenance/SBOMs and the
   signature at the summary's digest. Verify anonymously using the commands above.
5. Check the second job published a GitHub Release containing `install.sh`,
   `self-host.sh`, `docker-compose.yml`, `Caddyfile`, `prod-init.sh`, `env.example`,
   `IMAGE_DIGEST`, `SHA256SUMS` and `SHA256SUMS.sigstore.json`. Compare `IMAGE_DIGEST`
   and the release notes with the image job's index digest. Verify the checksum
   signature and all seven payload checksums as above; test anonymous asset
   downloads.
6. On a fresh VM, run the one-line command through browser setup, sign-in and
   stop/start persistence. Repeat with a real domain for DNS/TLS acceptance.
   Record the tag, digest, host and result in the PR; fake-Docker contracts do
   not prove this. Complete the native arm64 installation check above.
7. Copy the successful release tag and index digest into the examples in this
   section.

The **fresh-VM run from `install.sh` and the arm64 installation check with the
release's digest remain acceptance steps for the maintainer** (#6). Full `make test`
remains a pre-merge gate; the local workflow/installer checks need no database.

## Diagnostics and reporting a problem

In **Benutzer**, an administrator can select **Problem melden**, read the disclosure,
and choose **Diagnosepaket herunterladen**. Only `OWNER_ADMIN` can download
`POST /api/admin/diagnostics`; `GET` on the same path supplies the configured support
link. The response is an uncached attachment. Collection writes no server-side
archive or report state; an INFO audit line `diagnostics_download` carries its request ID.
Download first, review the archive, then manually attach it to an issue or email with
steps, expected/actual behavior and the displayed request ID. Nothing is uploaded or
sent automatically. The client remembers the last valid server-error ID in memory
until reload or successful login/logout; it never adds it to the support URL.

On a portable installation, use the existing app image without starting the stack:

```sh
bash scripts/self-host.sh diagnose
bash scripts/self-host.sh diagnose --out /private/path/support
```

The default directory is `diagnostics/` beside `.env.selfhost` (or the selected private
config). Newly created directories are mode 0700; existing directories keep their mode
and must be writable. Archives are mode 0600, and the printed path names a
`verwalino-diagnostics-<UTC>.tar.gz`. Default diagnostics directories are excluded from
Git and image build contexts; keep a custom output directory private too. An existing
same-second filename is never overwritten; retry with a new timestamp. Failed collection
publishes no archive. Symlink output directories are refused.

The shell wrapper only handles arguments, private output publication, `compose ps --all
--format json`, the last 2,000 physical lines of `compose logs app`, and the one-shot
`python -m app.diagnostics` invocation inside the app image. It reads the schema head
with `compose exec db psql` as `app_migrator` and passes it via `--schema-head`;
tenant counts still use `app_rw`. It does not start services,
run migrations or invoke an upload service. Bundle collection,
filtering and serialization live in Python. Installer contracts use fake Docker; this
is not a claim of live-stack acceptance.

| Member | Contains | Omits |
| --- | --- | --- |
| `manifest.json` | Format/time, application version, release target, recognized `HV_RELEASE_ID` and SHA-256 image digest when known | Image registry/name, arbitrary release text, host/user names |
| `environment.json` | API: normalized deployment mode, application version and tenant-facing feature switches only. CLI: Python version, OS family, effective `HV_*` keys with type/length shapes and boolean switches; secret-like keys show only `<set>`/`<unset>` | API: global configuration shape. Both: configuration strings, URLs, paths and secrets |
| `containers.json` | Known Compose service identifiers, state and health; `null` for API bundles | Container names/IDs, commands, ports, mounts, labels and raw Docker output |
| `database.json` | CLI: supplied migration head and organization count. Both: numeric tenant-table counts with collection status and scope | API: installation-wide organization count and migration head (both `null`). Both: organization identifiers/names, rows, schema/driver error messages and connection details |
| `errors.log` | Last 500 WARNING/ERROR/CRITICAL records: timestamp, severity, request ID and exception class when available | All free-form messages, traceback source/paths, SQL values, bodies, cookies, names, emails, addresses and credentials |
| `README.txt` | Sharing instructions and collection limits | Installation/user data |

Every source log line passes through `app.core.scrub.scrub_text`; only structural fields
then survive. Raw messages are excluded even when a name or body has no recognizable
pattern. Logs are bounded to 8,192 characters per source line and 2,000 source lines.
UUID request IDs stay opaque; records whose other IDs are recognized as personal data
or credentials by the scrubber are omitted. Keep personal data out of request IDs and
release identifiers, since arbitrary names cannot be distinguished from opaque IDs. Recognized release IDs
are Git hex revisions, UTC `YYYYMMDDTHHMMSSZ` stamps or semantic versions; other labels
are omitted. Portable CLI bundles obtain a digest from the selected pinned image;
API deployments may supply `HV_IMAGE_DIGEST=sha256:<64 hex digits>` when known.
Local builds report an unknown digest rather than guessing.
Client-selected request IDs that survive filtering pass through the bundle verbatim;
do not put personal data in them (see [Request IDs and optional error tracking](#request-ids-and-optional-error-tracking), introduced in #84).
`errors.log` supports correlation with the user's own logs, not replay of a failure.

The API feature allowlist covers API documentation, financial computation, invoice
extraction, declaration import and declaration Q&A. Deployment mode normalizes the
existing error-tracking environment label: `selfhost` or `hosted` (including `hosted-*`);
unrecognized labels produce `null` rather than exposing an operator's custom label.

Database collection uses the runtime **app_rw** role in a read-only transaction, with
five-second statement bounds. API counts use explicit organization filters and the authenticated organization/user
RLS context. CLI counts aggregate RLS-visible rows across organizations without a user
identity; stricter source/user policies may hide rows. Counts are diagnostic observations,
not a data inventory. The organization count is collected only for the CLI.
Unavailable metadata stays null/marked unavailable. The API keeps migration head
`null`: the runtime role lacks SELECT on `alembic_version`, and API collection never
probes it or changes grants. The installer supplies the head using its existing
migrator access; the builder validates its format before inclusion.

The API buffer is shared by workers on one host through `HV_DIAGNOSTICS_DIR`
(default `/tmp/verwalino-diagnostics` inside the container), a private mode-0700
directory. This is an API process setting, not an installer config key; custom
deployments must give all web workers in ONE container the same directory; separate
containers must not share it because PID-keyed files would collide or evict each other. Each worker appends
structural records to its mode-0600 `<pid>.jsonl`, compacted to the latest 500.
Separate `<pid>.<organization-id>.jsonl` reserves keep the latest 50 per organization;
each reserve file is bounded to 50 records. Readers combine live workers' files,
retain the latest 500 overall plus the latest 50 per organization, and remove dead
workers' files. Only the authenticated organization's records enter its bundle;
organization tags remain internal, and records without a validated organization
are excluded. Disk failures can make records unavailable; no raw log fallback is used.
This transient buffer is per host; hosted multi-host aggregation is out of scope.
Container replacement clears the default temporary directory. Use the CLI for the
bounded Docker history and container states.

`HV_SUPPORT_URL` defaults to `https://github.com/itskeKs/verwalino/issues`. It accepts
an HTTP(S) URL without credentials. Set it in the API process environment; portable
Compose forwards an exported value (it is not a `.env.selfhost` key). The dialog opens
the link only when selected, without attaching a bundle or adding request data.

**Reproduction contract:** `test_seeded_request_failure_keeps_request_id_and_error_class`
forces a test-only route to raise `RuntimeError`, captures the safe 500 response ID,
builds the archive and finds that ID plus the error class in `errors.log`, with the
private message absent. `test_api_bundle_correlates_seeded_failure_without_other_organization_logs`
exercises the same path through the admin download and excludes another organization's
failure. These deterministic tests establish correlation for a seeded failure. A report
still needs the user's reproduction steps; the archive deliberately contains no data
or request body to replay. Tests also iterate every tar member for forbidden fixture
strings and exercise the installer with fake Docker.

## Hosted server

The hosted service runs on the Contabo server with Debian 13; the bootstrap also accepts Ubuntu, untested.
It uses the portable services with the [managed app overlay](#production-app-mode-and-mail-opt-in)
in HTTPS mode. A GitHub workflow logs in over a second SSH key of the admin user, restricted to
the deploy script. Off-site encrypted backups and the restore drill belong to #42.
Placeholders: `SERVER_IP`, `verwaltung.example.org`; the admin user is called `chris` below.

Caddy is the one reverse proxy for the self-host install and the hosted server
([ADR 0019](docs/adr/0019-caddy-is-the-one-reverse-proxy.md)). Hosted production mounts the installer's
`infra/Caddyfile` itself, and the [staging site block](infra/Caddyfile.staging) keeps the installer's headers and body
limit; `StagingLayoutTests` in `scripts/test-server-deploy.py` (run by `make test-installer`) fails when either differs.
Traefik exists only in the owner's local `docker-compose.prod.yml` stack.

### Bootstrap

From a checkout, as root once (safe to repeat; it resets the firewall to exactly the rules below):

```bash
scp scripts/server-bootstrap.sh ~/.ssh/id_ed25519.pub root@SERVER_IP:
ssh root@SERVER_IP 'bash server-bootstrap.sh chris id_ed25519.pub verwalino'
```

`server-bootstrap.sh ADMIN_USER PUBKEY_FILE [HOSTNAME]` installs the packages (`ufw`, `fail2ban`,
`unattended-upgrades`, `cron`, `jq`, git), creates the admin user with passwordless sudo and the key(s) from
the file, writes `/etc/ssh/sshd_config.d/10-hardening.conf` (no root, no passwords, `AllowUsers ADMIN_USER`),
opens 22 (rate-limited), 80 and 443, installs Docker and Compose from Docker's repository, limits journald
(500 MB, one month) and the Docker default log driver (`local`, 3 × 10 MB), adds 4 GiB swap when the host
has none, and sets the time zone (`TIMEZONE`, default `Europe/Berlin`) and, if given, the host name. Afterwards
only `ADMIN_USER` can log in.

### Folders and ownership

Everything belongs to the admin user, who is also a member of `docker`; nothing needs a second account.

| Path | Mode | Holds |
|---|---|---|
| `/srv/verwalino/app` | 755 | checkout of this repository; the deploy script moves it to the release tag |
| `/srv/verwalino/config` | **700** | `.env.selfhost` (**0600**, the installer insists), `deploy_key` (read-only GitHub deploy key for `git fetch`) and the installer's lock directory |
| `/srv/verwalino/backups` | 700 | `<timestamp>[.NNNNNN][-label]/` backups (directories 0700, files 0600) |
| `/srv/verwalino/logs` | 750 | `deploy-<timestamp>.log` (0640), `backup.log` |
| `/srv/verwalino/data` | 755 | Reserved for a future owner-approved migration. The hosted app overlay keeps both named Docker volumes, `verwalino_pgdata` and `verwalino_documents`. |

```bash
sudo install -d -o chris -g chris /srv/verwalino /srv/verwalino/{app,data}
sudo install -d -o chris -g chris -m 750 /srv/verwalino/logs
sudo install -d -o chris -g chris -m 700 /srv/verwalino/{config,backups}
ssh-keygen -t ed25519 -N '' -C verwalino-server-readonly -f /srv/verwalino/config/deploy_key   # add the .pub as a read-only GitHub deploy key
git clone -c core.sshCommand='ssh -i /srv/verwalino/config/deploy_key -o IdentitiesOnly=yes' \
  git@github.com:itskeKs/verwalino.git /srv/verwalino/app
```

The repository is public, so an HTTPS remote works without the deploy key too.

**Limitation.** The first-setup steps below match the managed app overlay only up to
the last release whose base stack used the named volumes. From the release that binds the
[portable data directory](#portable-data-directory), the manual `self-host.sh start`
writes PostgreSQL and documents to `infra/data` under the checkout. The managed app overlay
and `scripts/server-backup.sh` use the named volumes `verwalino_pgdata` and
`verwalino_documents`, which a new server does not have. A new hosted server therefore
cannot be set up this way until the hosted stack has moved to the data directory. The
[`move-data` command](#existing-installations-with-named-volumes) exists, but the production migration is
a separate step that runs only on the owner's explicit go-ahead; no other procedure is documented yet.
The existing production server is unaffected: its volumes exist and the overlay keeps them.

For a release with a named-volume base stack, initialize and start the stack
once by hand with a [verified image digest](#published-image-verification):

```bash
cd /srv/verwalino/app; export VERWALINO_CONFIG=/srv/verwalino/config/.env.selfhost
bash scripts/self-host.sh init --https verwaltung.example.org --image 'ghcr.io/itskeks/verwalino@sha256:<64-hex-digest>'
bash scripts/self-host.sh start
```

Create the first organization as in the [first installation](#portable-docker-first-installation).
On a named-volume release, run the first `start` in a terminal to see the setup token that the
deployer masks. To pull the image, make the GHCR
package public (package settings → visibility) or run `docker login ghcr.io` once as `chris` with a `read:packages`
token.

### Deploy key

Create a key pair that is used for nothing else and put the private half into the secret `DEPLOY_SSH_KEY` of the
GitHub environment `deploy` ([who can deploy](#who-can-deploy)). On the
server append the public half to the admin user's `authorized_keys`, restricted to the deploy script:

```bash
ssh-keygen -t ed25519 -N '' -C verwalino-ci -f ci_key && scp ci_key.pub chris@SERVER_IP:   # local
# on the server, as chris:
cat >> ~/.ssh/authorized_keys <<EOF2
command="/srv/verwalino/app/scripts/deploy-server.sh \$SSH_ORIGINAL_COMMAND",restrict $(cat ci_key.pub)
EOF2
rm ci_key.pub
```

The workflows send only a command string over SSH: `v1.2.3` for production, `site <sha>` for the website,
or `staging <sha|vX.Y.Z>` for staging. The user's shell expands `$SSH_ORIGINAL_COMMAND` into arguments
of the script. It accepts exactly one stable release tag (`vX.Y.Z`, no suffix or leading zeroes),
`site <40-lowercase-hex-sha>`, or `staging <40-lowercase-hex-sha|vX.Y.Z>`. Every other shape exits 2
before logging, locking or Docker work. `restrict` switches off forwarding, PTYs and agent. The user has
sudo and Docker, so this key is as sensitive as the admin key: the forced command and strict grammar
are its only limits. Fill `DEPLOY_KNOWN_HOSTS` with the output of `ssh-keyscan -t ed25519 "$DEPLOY_HOST"`,
where `DEPLOY_HOST` is exactly the host name or IP stored in that secret, after comparing the key with
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the server. `StrictHostKeyChecking=yes` matches that name;
an IP-only entry does not match a host name in `DEPLOY_HOST`.

### Deploy flow

1. Push `vX.Y.Z` ([release checklist](#maintainer-release-checklist)). `Release image` publishes and signs it.
2. When that run succeeds, [Deploy hosted server](.github/workflows/deploy.yaml) (`workflow_run`) calls
   `ssh chris@host vX.Y.Z`, if the repository owner started that run (and re-ran it, if it was re-run) and the tag
   is the commit it built ([who can deploy](#who-can-deploy)). **Actions → Deploy hosted server → Run workflow**
   from branch `main` with a `tag` redeploys any published tag (repository owner only); on the server,
   `/srv/verwalino/app/scripts/deploy-server.sh vX.Y.Z` does the same.
3. [`scripts/deploy-server.sh`](scripts/deploy-server.sh) validates the optional private
   [production app config](#production-app-mode-and-mail-opt-in) before any side effects. It checks that the external network
   `verwalino-staging_proxy` exists if the operator's `config/Caddyfile.hosted` exists; a missing network
   exits 2 with its creation command before checkout, backup, pinning or service operations. It then
   recovers the existing site image reference, refusing before checkout if it cannot. It fetches tags
   and checks the tag out (it must exist and be on `main`). It sets the three public snippets
   `infra/Caddyfile`, `infra/Caddyfile.staging` and `infra/Caddyfile.site` to `0644` after the tag
   checkout and again if a failed release restores the previous checkout. Under the script's
   `umask 027`, Git would leave changed snippets at `0640`, which the isolated validator cannot read.
   A snippet the checkout lacks is skipped. On the tag checkout, a symlink in place of a snippet or of
   `infra` itself fails the release, because `chmod` would follow it out of the checkout and the proxy
   would mount it; a failed `chmod` on a regular file fails it too. After a failed release restores the
   previous checkout, the same condition is reported and the file left unchanged, and the exit code
   stays that of the failed step. The staging export refuses a symlink the same way for the three
   snippets and for `infra/db/prod-init.sh`: a symlink in the exported revision fails the staging deploy
   before any image pull. It skips nothing: a revision that lacks one of these files fails at the export.
   The forced command runs the script from the checkout in place before the run, so a script
   change first applies to the release after the one that ships it.
   The script validates the wrapper after setting the modes, before pulling the image, backup,
   image pinning or the installer. Validation uses read-only mounts/root, no network,
   `--cap-drop ALL --cap-add NET_BIND_SERVICE` (required by the stock
   binary's file capability) and `no-new-privileges`. Failure preserves the running Caddy configuration.
   With the app opt-in, the checked-out tag must contain `infra/docker-compose.hosted-app.yml`,
   and its Compose chain must pass `config -q` here. Either failure exits 2 and restores the previous
   checkout before any image pull, backup or pinning; no running service is changed.
   It then pulls `ghcr.io/itskeks/verwalino:vX.Y.Z`, resolves its digest and runs
   [`scripts/server-backup.sh`](scripts/server-backup.sh) as `pre-vX.Y.Z`, writes the digest to `VERWALINO_IMAGE`
   in the config, runs `scripts/self-host.sh start` (pull by digest, stop the app, migrate, start, wait for
   healthy) when the app opt-in is absent, and polls `/api/health/ready` for up to 120 s.
   With the opt-in, the managed Compose start below replaces the installer start.
   The run is logged to
   `/srv/verwalino/logs/deploy-<timestamp>.log`.
4. On failure it prints the last 100 app log lines and the previous tag, commit and image, and exits non-zero.
   There is **no automatic rollback**: the schema may already be migrated, so starting an older image is not safe
   (#9, #76). Before the digest is pinned, a failure restores the previous checkout. Fix forward with a new tag,
   or restore the pre-deploy backup.

Secrets of the workflow (secrets of the environment `deploy`, names only): `DEPLOY_HOST`, `DEPLOY_USER` (the admin
user), `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`. The token is read-only (`contents: read`) and the job uses no other
secret.

### Who can deploy

Three jobs reach the server: [Deploy hosted server](.github/workflows/deploy.yaml),
[Deploy staging](.github/workflows/deploy-staging.yaml) and the `deploy` job of
[Website](.github/workflows/website.yml). Each names the GitHub environment `deploy` and runs only when
`github.triggering_actor` is the repository owner. The production deploy also requires the owner as
`github.actor`, so a manual run that someone else dispatched stays skipped when the owner re-runs it. The first two also start on their own after an image run
(`Release image`, `Build main image`); such a start further requires that the owner started that image run and,
if it was re-run, re-ran it (`workflow_run.actor` and `workflow_run.triggering_actor`). So the job is skipped
when someone else re-runs a deploy run, and also when someone else re-runs an image run. After an image run,
Deploy hosted server additionally fails before it reaches the server unless `refs/tags/vX.Y.Z` of this repository
is the commit that run built: a branch that only carries a tag's name deploys nothing.

`make test-ci-plan` fails when a job reads a `DEPLOY_*` secret without the environment and the owner condition,
or, in a workflow with a `workflow_run` trigger, without the `workflow_run.triggering_actor` condition.

The four `DEPLOY_*` secrets live in that environment, which accepts only the branch `main`: a workflow run of
another branch or of a tag cannot read them. Keep no repository secret of these names beside them, because a
repository secret is handed to a workflow run of any branch.

The repository settings that go with this are not part of the tree:

- only the owner updates `main`;
- only the owner creates, moves or deletes a tag, whatever its name;
- workflows of a pull request from a fork by an outside contributor run only after approval.

### Production app mode and mail opt-in

This is an owner-controlled server configuration, independent of the optional
`config/Caddyfile.hosted` proxy wrapper. After installing a reviewed release containing
[`infra/docker-compose.hosted-app.yml`](infra/docker-compose.hosted-app.yml) and the updated
deploy script, create `/srv/verwalino/config/.env.hosted-app` as a regular file with mode **0600**:

```dotenv
HV_DEPLOYMENT_MODE=hosted
HV_PUBLIC_HOST=app.verwalino.de
HV_ALLOWED_HOSTS=app.verwalino.de,localhost,127.0.0.1
```

The file's presence opts release deploys into the app overlay. The public hostname comes
from this private file; the overlay hard-codes no domain or hosted default. Omitting
`HV_DEPLOYMENT_MODE` defaults to `selfhost`; an explicitly empty or invalid value is refused.
The mode remains the owner's decision; app.verwalino.de runs in `hosted` mode from the first
overlay deploy (owner decision, #150). `hosted` enables public signup/email confirmation,
disables first-run setup, enforces hosted free-plan quotas, and selects the strict login rate
limits (10 failed attempts/IP or 5/email in 15 minutes; 30-minute lockout, repeated lockouts
doubling up to 24 hours). `selfhost` with a public host is the variant for an installation
that wants password recovery with SMTP but no public signup; it keeps the selfhost policy and
relaxed login limits.

Only these three unquoted `KEY=value` keys are accepted, once each; blank lines and
full-line comments are allowed. The file is read as data, never sourced. Mode must be
`selfhost` or `hosted`; the public host must be a lowercase DNS hostname, at most
253 characters with labels at most 63, without scheme, credentials, path or port.
`HV_ALLOWED_HOSTS` is required: a comma-separated list without spaces, wildcards or empty entries that
includes the exact public host and `127.0.0.1` for health checks, as shown above.
Each entry follows the public host's DNS rules, with IPv4 literals and `localhost` also allowed.
Leading/trailing commas and consecutive commas are refused. The deploy script merges this
list with the installer's allowed hosts, removing duplicates: `localhost` and `127.0.0.1`
are always present, as is `VERWALINO_DOMAIN` in HTTPS mode.
Invalid settings, duplicate/unknown keys, symlinks or non-0600 permissions exit **2**
before log creation, locks, checkout, backup, pinning or service operations.

Keep the existing SMTP settings and generated secrets in `.env.selfhost`; never add these
three app keys there. Hosted mode requires a nonempty `HV_SMTP_HOST` in that private config;
a missing, empty or whitespace-only host exits 2 before any side effects, even if the caller
exports a host. The existing HTTPS config should have
`VERWALINO_DOMAIN=app.verwalino.de`, matching the public routing hostname. In `https` mode,
`HV_PUBLIC_HOST` must equal `VERWALINO_DOMAIN`; a mismatch exits 2 before any side effects.
Local mode skips this equality rule because no public hostname is routed; the public host is then used only for mail links.
The installer validates its own file via `status` before checkout. Immediately after checkout,
the deploy script checks that the app overlay exists and validates Compose quietly, before
image pull, backup or pinning. The managed server start then takes
the installer lock, pulls the pinned app, waits for the database,
stops an existing inbox worker, the app and the declaration worker, migrates, starts the
app with the overlay and then the declaration worker, waiting for each to become healthy
before starting Caddy. A worker that does not become healthy fails the release and
releases the installer lock. It never briefly starts the app in another mode.
If the hosted proxy wrapper is present, the app/proxy/site overlays form one chain for
these operations, preserving Caddy's imports, site image and networks. A managed start
does not issue portable first-run setup tokens; use this opt-in for the existing server,
or hosted public signup on an empty database. Keep both private configs in the operator's
separate secure config backup; the server backup's `config.env` contains only `.env.selfhost`.

The overlay replaces the portable data binds at the same container paths with the existing
hosted named volumes. The inbox worker retains read-only access to the documents and its separate
ClamAV mount. The overlay forwards the three private settings to `app` and only `HV_DEPLOYMENT_MODE` to
`declaration-worker`, which validates provider destinations by it. `migrate` and `inbox-worker`
do not read this deployment policy. The installer's `bootstrap` service also retains the
default `selfhost` policy: `admin_cli` run through that service skips hosted quota locks,
including during `quota-recount`. For a recount, use the configured migrator environment
and document store described above with `HV_DEPLOYMENT_MODE=hosted` explicitly set;
the installer bootstrap service does not forward that mode or mount the document store.

Keep `.env.hosted-app` in place while the hosted data lives in named volumes.
Without that file the release script invokes the portable installer, which
[refuses the legacy data layout](#existing-installations-with-named-volumes) before
running Compose when the portable database directory is empty. Use the managed
release deploy path to apply app settings and resume the hosted services.
There is no automatic rollback; keep the existing schema compatibility/restore procedure.

Owner acceptance on the server (these are live checks, not proven by fake-Docker contracts):

1. Before the first hosted deploy on an existing document store, apply **0146** and run
   `python -m app.admin_cli quota-recount --org <organization-uuid>` for every existing
   organization, using the migrator connection, document storage root and explicit
   `HV_DEPLOYMENT_MODE=hosted` environment described in the quota reconciliation instructions
   above. The installer's `bootstrap` service runs as selfhost and skips hosted quota locks.
2. The first deploy of the release containing this change still runs the **old script**
   already on the server: checking out the release does not reload the running script.
   The new script is active from the **following deploy**. After that first deployment has
   installed the reviewed files, create `.env.hosted-app` as shown (`hosted`, `app.verwalino.de`),
   verify the SMTP values in `.env.selfhost`, then redeploy with
   `/srv/verwalino/app/scripts/deploy-server.sh vX.Y.Z` using the reviewed release tag.
   Require successful app readiness and no hosted ASGI startup configuration refusal
   (both valid SMTP and the public host are required).
3. Fetch `https://app.verwalino.de/api/meta`: require `deployment_mode: hosted` and
   `mail_available: true`. This checks configuration only, not SMTP delivery.
4. Complete public signup at `https://app.verwalino.de/signup` with a fresh test email:
   receive the confirmation, confirm with the chosen password and log in to the new organization.
   Review that test organization under the existing retention/deletion procedure.
5. Use **Passwort vergessen?** for that account against the configured SMTP. Receive the HTTPS
   link on `app.verwalino.de`, reset the password, log in with the new password, and confirm
   the link cannot be reused.
6. Negative checks: a mistyped file (invalid mode, a public host that differs from
   `VERWALINO_DOMAIN`, a missing host in the list) and a redeploy of a tag that predates the
   overlay must both stop before any pull, backup or restart; the running app stays untouched.

The [website runbook](docs/operations/website-hosting.md) covers the independent proxy/site opt-in.

### Staging and hosted canary

The hosted-only [staging and canary runbook](docs/operations/staging-and-canary.md)
covers first enablement, independent credentials, synthetic fixtures, alerts and rollback.
The maintainer sets DNS `staging.verwalino.de`, the private `.env.staging` file, the canary and alert repository
secrets and the `DEPLOY_*` secrets of the environment `deploy` ([who can deploy](#who-can-deploy)); the first real
deployment and alert-delivery checks remain operator work (#25).

Staging is Compose project `verwalino-staging`, using
[`infra/docker-compose.staging.yml`](infra/docker-compose.staging.yml) alone, its own database/backend network
and volumes `pgdata_staging`/`documents_staging`. Its app and hosted Caddy share the dedicated external
`verwalino-staging_proxy` network; production's app remains on `verwalino_proxy`.
The declaration worker uses the staging worker database credentials and shares
the app's image digest, session secret and documents volume. It joins the private backend and its own
project-scoped `egress` network for provider access, never the proxy network, and
publishes no ports. The declaration worker also processes invoices, under the same
`HV_INVOICE_EXTRACTION_ENABLED` switch as `staging-app` (default on), so staging processes invoices after its next deploy
([invoice processing in the portable stack](#invoice-processing-in-the-portable-stack)).
Staging runs hosted mode and restricts every SMTP submission (including document mail and signup confirmations)
to the single required `CANARY_EMAIL` via `HV_MAIL_ALLOWLIST`, checked at the shared submission boundary
before any SMTP connection. Empty/malformed allow-lists block all submissions; refusals log no address.
[`infra/Caddyfile.staging`](infra/Caddyfile.staging) routes `staging.verwalino.de` to `staging-app:8000`,
adds `noindex, nofollow` and disallows all crawlers in `/robots.txt`. Enable the
[`Caddyfile.hosted`](infra/Caddyfile.hosted) wrapper and
[proxy overlay](infra/docker-compose.hosted-proxy.yml) as described in the runbook so production releases
preserve staging and website routing together. The wrapper imports production, staging and site;
production deploys apply both hosted overlays in one Caddy recreation. The generic installer is unchanged.
The staging import is unconditional: enable website/staging routes only once `staging.verwalino.de`
resolves to this server. Use a separate SMTP account for staging. Before any Docker call, staging
refuses with exit 2 if its session secret or any database password reuses a production secret from
`VERWALINO_CONFIG` (normally `/srv/verwalino/config/.env.selfhost`).

[Build main image](.github/workflows/build-main-image.yaml) runs on relevant main pushes, excluding website-only
and docs-only changes. It publishes only `:sha-<sha>` with provenance, SBOMs and a keyless cosign signature.
[Deploy staging](.github/workflows/deploy-staging.yaml) runs after that workflow succeeds for a main push
in this repository and sends its completed SHA as `staging <sha>` with the existing key, for the
[repository owner only](#who-can-deploy).
[Release image](.github/workflows/release-image.yaml) remains for stable tags and installer bundles only.
The target verifies main ancestry, exports its own runtime files and validates the hosted wrapper with
that revision's snippets before image pulls or service operations. The three public Caddy snippets are
exported with mode 0644 so the isolated validator can read them; private configuration stays mode 0600.
The staging app and operations containers each mount one writable `/tmp` tmpfs, limited to 128 MiB
with `noexec` and `nosuid`.
The forced command executes `/srv/verwalino/app/scripts/deploy-server.sh` from the production
release checkout, so changes to `deploy_staging`, including the stop/start order and worker startup
below, reach the server only with a production release; a staging deployment from main does not
apply them. The staging deploy then resolves a registry digest without moving the
production checkout and starts the staging database. When the exported Compose file defines a declaration
worker, it stops the staging app and worker together before migration; otherwise it stops only the app
through Compose and stops any running newer worker by its staging project and service labels before
migration. It then migrates, recreates the app, waits for health and probes readiness inside the container.
The probe is repeated up to 24 times (3 s timeout, 3 s pause, 141 s at most), because the first answer right
after "healthy" can be slow. When no check answers, the deploy fails at "staging health check" with a message
naming the bound and the last error (`timeout`, `connection refused` or `HTTP <status>`), before the worker
start and before `.env.staging` changes.
If defined, it starts the declaration worker and waits for health before recording the digest and SHA
in `.env.staging`; an absent worker is not restarted. An unhealthy defined worker fails the deploy without changing that file and releases
the deploy lock; no config lock is acquired. The log prints the previous successful
SHA. To roll back staging, send `staging <previous-sha>` with the same key; an older image must be compatible
with the migrated schema. There is no automatic schema downgrade or rollback.

[Hosted canary](.github/workflows/canary.yaml) runs every 15 minutes against `https://app.verwalino.de`:
login → check leftover count → create an unused property → read the fixed synthetic tenant ledger with an explicit scope → delete
its new property, including on ledger failure. Create its dedicated organization/user once with the admin
CLI and prepare the fixture described in the runbook. A first failure files a `canary` issue via the existing
scenario reporter, deduplicated under fingerprint `canary` while an issue is open. Later failing runs comment
on that issue even if steps/errors change. German e-mail through the pinned mail action runs only after
successful creation of a new canary issue.
More than 10 `Canary Prüfung…` properties in its organization refuses the journey and alerts through
that same path. Manually inspect/delete only unused synthetic leftovers as described in the runbook;
preserve the fixed ledger fixture and retention rules.

Additional secrets: `CANARY_EMAIL`, `CANARY_PASSWORD`, `ALERT_EMAIL` (`alarm@verwalino.de`), `ALERT_SMTP_URL` (TLS-required SMTP
connection URL) and `ALERT_SMTP_FROM`. The five-minute job timeout gives a nominal **15 + 5 = 20 minute**
alert budget; GitHub scheduling delays and SMTP delivery remain external limits, not a hard SLA.
At 96 runs/day, plan about 2,900 runner minutes/month at the one-minute job billing minimum;
the public repository is currently free, while private Actions would consume allowance/billable minutes.

### Website container

The public website is an independent static image, `ghcr.io/itskeks/verwalino-site:<git-sha>`.
The hosted operator opts in with [infra/docker-compose.hosted-proxy.yml](infra/docker-compose.hosted-proxy.yml)
and [infra/docker-compose.site.yml](infra/docker-compose.site.yml) in addition to the portable compose file.
The operator-owned `config/Caddyfile.hosted` is copied from [the hosted wrapper](infra/Caddyfile.hosted),
importing the production, staging and site snippets together. The default compose file, Caddyfile and installer stay unchanged.
The [website hosting runbook](docs/operations/website-hosting.md) gives the exact one-time setup and commands;
the server needs a reviewed app release containing these deployment files before the first site deployment.

Only Caddy publishes ports. It serves `app.verwalino.de` through the existing app network,
`verwalino.de` through `site:8080` on the separate internal `site` network, and redirects
`www.verwalino.de` to the apex with HTTP 308. The site has a read-only root, uid/gid 10001,
all capabilities dropped, no privilege escalation, no credentials or host mounts, and only a 1 MiB
`/data` tmpfs for Caddy housekeeping. Neither app nor db joins its network.

On pushes to `main` affecting `website/` or its workflow, [Website](.github/workflows/website.yml) first
checks i18n, lint, the build and links; then publishes amd64/arm64 images tagged only with the full SHA,
attaches BuildKit provenance/SBOMs, signs the index with keyless cosign, and sends only `site <sha>`
through the existing deploy key. PRs only run checks. Production, staging and site use separate groups
(`deploy-hosted-server`, `deploy-hosted-staging`, `deploy-hosted-site`), so queued runs cannot replace each other.
The shared server lock immediately refuses a concurrent deployment; retry after the active run finishes. An active deployment is never cancelled.

`scripts/deploy-server.sh site <sha>` refuses a disabled extension, pulls the SHA tag, requires a matching
registry SHA-256 RepoDigest, recreates **only** `site` using `tag@digest`, and requires HTTP 200 on `/`
from the running Caddy container over the site network. It performs no checkout, backup, migration or
private configuration write. As with app deployment, Docker verifies pulled content and the resolved digest
pins recreation; the server does not independently verify cosign signatures. CI signing is separate.

The log prints `previous site sha: <sha>` and `rollback: site <sha>` before recreation. Roll back by
sending `site <previous-sha>` through the same key, or running that command on the server's script.
There is no automatic rollback. The compose extension requires `VERWALINO_SITE_IMAGE`; set a SHA tag
plus digest pin from the outset. Keep the previous image in GHCR. App releases preserve an already-enabled Caddy extension;
manual portable-installer operations require reapplying the hosted Caddy override as described in the runbook.

### Backups

[`scripts/server-backup.sh`](scripts/server-backup.sh) writes `/srv/verwalino/backups/<UTC timestamp>[.NNNNNN][-label]/`:
`db.dump` (`pg_dump` custom format), `documents.tar`, `config.env` (a copy of the config, secrets in clear:
keep the directory private and encrypt before it leaves the server), `MANIFEST` and `SHA256SUMS`. It keeps the
newest unlabelled backup of each of the last 14 days and 8 weeks and the 10 newest backups with any label.
The UTC timestamp is `YYYYMMDDTHHMMSSZ`. Repeating a backup with the same timestamp and label adds
`.000001`, `.000002`, and so on before the label, continuing after the highest retained counter.
Existing backups are never overwritten; the padded counters preserve retention order, including for unlabelled backups.
`scripts/server-backup.sh manual` competes with `pre-<tag>` backups for those 10 places. Schedule it daily:

```bash
echo '0 3 * * * chris /srv/verwalino/app/scripts/server-backup.sh >> /srv/verwalino/logs/backup.log 2>&1' |
  sudo tee /etc/cron.d/verwalino-backup
```

These copies live on the same machine as the data, so they do not cover a lost server or disk. The server scripts still use
this separate backup format; integration with the installer's portable `backup`/`restore` and a future
`update` (#76) remains pending (marked `TODO` in both). Restoring this format is manual work for the maintainer: stop the app, load
`db.dump` with `pg_restore` into an empty database and unpack `documents.tar` into the volume, then rehearse it on
a throwaway host (#42).

### Runbook

```bash
cd /srv/verwalino/app; export VERWALINO_CONFIG=/srv/verwalino/config/.env.selfhost
bash scripts/self-host.sh status                                        # containers
docker logs --tail 100 "$(docker ps -q --filter label=com.docker.compose.service=app)"   # app log
less /srv/verwalino/logs/deploy-*.log                                   # last deploys, newest name last
docker restart "$(docker ps -q --filter label=com.docker.compose.service=app)"   # restart only the app
scripts/server-backup.sh manual                                         # extra backup before risky work
docker image prune -af --filter until=720h                              # old release images; running ones stay
```

The scripts and the workflow are covered by `make test-installer` (`scripts/test-server-deploy.py`; Docker, git,
curl, sleep and date are faked; `FAKE_DATE_EPOCH` controls the fixed UTC clock, and nothing touches a real host).
After a cancelled or broken CI deploy, check for and
remove `/srv/verwalino/logs/.deploy.lock` once no deploy is running. A stale `/srv/verwalino/backups/.lock`
(a run was killed) is removed by hand once no backup is running. Never
run `docker compose down -v` or delete the volumes.
A deploy workflow that was disabled by hand during a release is re-enabled in the same release,
before that release is declared done.

## Migration compatibility: 0029–0256

| Revisions | Effect on existing data and runtime compatibility |
| --- | --- |
| 0029–0122 | Adds financial, declaration, source custody and review data structures and guards. The 0028 runtime cannot interpret the new schema or enforce its later security rules. The 0028→0256 rehearsal preserves all old columns and rows with synthetic organization, user, document, draft/failed import and failed extraction-run data, but does not prove every live-data combination. |
| 0123 | Adds nullable replacement evidence and changes exception-completion functions/outcomes. Existing rows retain their old disposition; old clients cannot interpret new replacement outcomes. Downgrade refuses retained evidence. |
| 0124–0125 | Adds bank transactions and a nullable payment link, then enforces tenant/account coherence and immutable booked links. A 0122 database has no pre-existing links; inconsistent intermediate data is not silently repaired. |
| 0126–0127 | Adds append-only rent history and frozen special levies; replaces financial/source/report adapters. No old financial rows are rewritten. Older runtimes do not understand the new obligations/history. Their downgrades can drop populated new tables; they are not a safe recovery path. |
| 0128–0129 | Extends dunning provenance with default empty levy IDs, default zero interest and nullable snapshots. Existing amounts survive; new levy/interest provenance blocks downgrade. |
| 0130–0135 | Adds retained attachments, tasks, letters/PDF references, SEPA consent, immutable import and dunning batches. No original files are migrated. Most populated downgrades refuse; task downgrade drops its table. No blanket lossless rollback claim. |
| 0136–0137 | Adds default-active bank/vendor lifecycle and nullable property facts plus stricter reference triggers and read-only deletion-reference functions. Non-default lifecycle/property facts prevent downgrade. |
| 0138–0139 | Adds default-zero session generation and versioned auth functions, then grants only session validation to `app_review`. Positive generations block downgrade. An older runtime's unversioned auth does not enforce the new invalidations: **automatic 0122 runtime restoration on the new schema is unsafe**. |
| Parent references (accepted source 0140) | Replaces client-selected parent references with organization-bound composite foreign keys. Validates pending deferred checks and rejects existing invalid references without repair before replacing constraints. Adds a boolean-only, tenant-bound property existence check for scoped financial creation. Downgrade restores the original constraints and removes that check; an older runtime is not approved on this schema. |
| Browser setup (accepted source 0141) | Adds the private singleton setup-token table and a token-gated, serialized first-organization function. Removes direct organization INSERT from app_rw; the migrator CLI shares the creation SQL. A populated token table blocks downgrade to avoid silently losing pending/consumed state. Existing organization/user/membership rows are preserved. |
| 0142 | Adds global authentication throttle rows containing only scoped key hashes, failure windows, lockout expiry, last lockout start and escalation history, with narrow runtime DML. No existing rows or grants change. A populated table blocks downgrade to avoid losing lockouts. |
| 0143 (accepted source) | Allows a nullable template reference for built-in lease contracts and handover originals. Existing rows, composite template foreign keys, RLS and immutable PDF snapshots remain intact. Downgrade refuses while an original has no template; it never deletes originals or creates substitute templates. |
| 0144 (accepted source) | Adds private pending signup requests and token-bound SECURITY DEFINER functions; runtime roles have no direct request-table access. Successful confirmation atomically creates a separate tenant and deletes its request. Retained requests block downgrade. |
| 0145 (accepted source) | Adds global password reset requests with 32-byte token digests, context-free definer issuance/confirmation and bounded cleanup; runtime table access is revoked. The T57 trigger path revokes sessions and consumes links on password changes/deactivation. Tokens expire after one hour; successful reset marks all outstanding links for that user used. Login, issuance and confirmation share the active-user/live-membership lookup. Because that lookup now filters inactive users and unsupported roles itself, an address that is active in one organization and deactivated or memberless in another is no longer ambiguous: login and reset both resolve to the active account. A populated downgrade refuses to discard retained reset state; an empty downgrade exactly removes the new table, index, trigger and functions and restores the previous login lookup verbatim. |
| 0146 (accepted source) | Adds member-checked organization usage and reference-count functions for deduplicated document bytes (including visual extracts), complete property/unit counts and monthly USD usage. Adds nullable, nonnegative letter size metadata; old originals remain unchanged and `quota-recount` records legacy sizes in the existing audit log. Downgrade removes the functions and reconstructible size column, preserving originals and events. Older runtimes do not enforce hosted quotas. |
| 0147 (accepted source) | Adds organization erasure state, import admission metadata and lifecycle guards. Populated downgrade refuses. |
| 0148 (accepted source) | Reconciles expired personal retention in the aggregate preview; immutable vouchers/originals stay unchanged. Populated downgrade refuses to discard the reconciled decision semantics. |
| 0149 (parent 0148) | Adds the append-only maintenance reserve ledger with tenant/source RLS, coherent payout/cost/resolution links, lifecycle protection and computation-source locks. Adds counterparty-neutral `RUECKLAGENENTNAHME` payments. The retention catalog discovers the immutable evidence through its DELETE guard. Existing finalized snapshots and booked payments remain untouched. Populated ledger or payout evidence blocks downgrade; an empty downgrade restores the previous payment vocabulary and source digest. |
| 0150 (parent 0149) | Adds separate nonnegative heating advances to leases/history, tenant-bound HK payments and independent settlement totals/sources. Old frozen snapshots and digests retain their original shape. Existing draft statements need re-attestation after 0150 because the heating totals and sources now count as inputs. Empty downgrade restores the exact financial guard definitions; populated heating advances, HK payments or heating statement totals refuse downgrade. |
| 0151 (parent 0150) | Allows deletion of empty WEG annual and asset-report drafts. A statement-level financial-inputs lock precedes row locks; the database refuses retained bookings, reserve entries, scope bindings and financial evidence. The retention catalog keeps settlement runs conditional and includes these dependencies. Existing frozen snapshots and rows are untouched; downgrade restores the previous catalog and removes only the new deletion functions/triggers. |
| 0152 (parent 0151) | Repairs draft-deletion statement locking: runtime sessions require a valid organization principal before locking only that organization. Visible drafts remain creatable/readable without full source access; deletion metadata then reports a generic access restriction instead of revealing hidden dependencies. Downgrade restores the 0151 function bodies without changing financial rows or snapshots. |
| 0153 (parent 0152) | Classifies bank transactions as dependency-only conditional retention. Existing FK closure retains precisely the bank lines and accounts needed by immutable payments/evidence; no new voucher or person deadline is seeded. The erasure service neutralizes counterparty name/IBAN/purpose of a line whose retention end lies before the day of the run (a line that retained evidence still needs keeps them until its end, #1056, no migration) while leaving own-account metadata, payment bytes, bank links and import hashes unchanged. No account or evidence guard changes. Upgrade changes no rows; downgrade restores the exact previous catalog, ownership and grants. |
| 0154 (parent 0153) | Allows reasoned positive unit-contribution counter-entries up to the original amount and the currently booked backing. Updates only the reserve guard; existing ledger rows, audit events, ownership, grants and RLS remain intact. The shared financial-input lock serializes the cap with bookings. Downgrade restores the prior guard exactly when no positive counter-entry exists, otherwise refuses without rewriting history. |
| 0155 (parent 0154) | Sets only `reserve_ledger_entry.guard_reserve_ledger` to `ENABLE ALWAYS`, retaining append-only UPDATE/DELETE protection in replica sessions. Other triggers, data, rights and retention classification are unchanged. Downgrade restores ordinary `ENABLE TRIGGER`. The opt-in backup/restore rehearsal preserves the 300.00/-200.00 unit-correction pair and its 100.00 remainder, then checks the restored guard in replica mode. |
| 0159 (parent 0155) | Shares the private person-binding catalog between disclosure, individual erasure and organization personal-retention classification. Includes structured booked-payment recipients with their stored deadline or the existing value-date fallback. No financial/evidence data or runtime table grants change. The checked direct-binding adapter preserves person/source/financial admission. Downgrade restores prior functions exactly and refuses recorded organization decisions or restricted booked recipients. Reserved revisions 0156–0158 are outside this linear release ancestry. |

| 0160 (parent 0159) | Extracts the existing evidence-date precedence and eight-year rule into private shared deadline functions consumed by individual bindings and organization planning. A manual cost uses the later invoice/service date plus retained original deadlines; missing original dates use the existing original metadata fallback. Recipient lines retain their own source dates and the parent period, without inheriting sibling-owner dates. Existing financial rows, snapshots, digests and grants remain unchanged. Function-only downgrade restores the exact 0159 functions and ACLs; 0159's persisted-decision guards remain in force below it. |
| 0161 (parent 0160) | Adds targeted incidental reserve reason/audit cleaning only when the existing person command actually anonymizes an eligible person. Shared retention facts/deadlines still restrict retained booked recipients. Complete known longer names and surrounding text survive; identifying spans use `*` only when needed to fit 2,000 characters. A private person statement lock preserves contact permissions. Runtime reserve UPDATE is revoked; existing guards, retained originals, amounts and frozen snapshots/digests stay intact. Upgrade rewrites no rows; downgrade restores the exact previous functions/grant and removes the private helpers/triggers, retaining already scrubbed text. |
| 0162 (parent 0161) | Adds frozen asset-report recipients to the shared person-retention catalog and organization dependency graph. Both use the same recipient extractor and existing source deadline, including report-line evidence dates. Existing snapshots, names, amounts and grants are unchanged. Downgrade refuses while finalized addressed reports exist, otherwise restores the prior private functions exactly. |
| 0163 (parent 0162) | Extends the dunning context guard to dated successors of units in a finalized plan within the same organization and bound WEG scope. Original plan recipients remain valid for earlier claims. No rows, snapshots or amounts are rewritten. Downgrade refuses while successor-backed contexts exist; otherwise restores the exact former validator. |
| 0164 (parent 0163) | Adds `unit_household` with independent dated occupied/vacancy counts, forced RLS and a composite organization/unit FK. No prior counts are inferred and no existing rows or snapshots are rewritten. New persons-key calculations require saved history. Downgrade refuses while household rows exist. |
| 0165 (parent 0164) | Widens both persisted settlement bases to `NUMERIC(28,6)` without rescaling or changing existing values, and installs the existing organization lifecycle guard on `unit_household`. Downgrade holds the type-change lock and refuses any raw basis outside `NUMERIC(12,6)`; representable rows are retained exactly. |
| 0166 (parent 0165) | Adds nullable `property.federal_state` with the sixteen state codes. Existing properties remain NULL (nationwide holidays); no state is inferred from addresses. Existing claims, letters and snapshots are unchanged. Downgrade refuses while a state is saved, otherwise removes the empty field. |
| 0167 (parent 0166) | Adds non-null immutable `resolution_register_entry.resolution_date`, copied from the related meeting. Backfill locks the register and its source tables, verifies the resolution, meeting, property and organization relationship, and refuses orphan or inconsistent sources. Every existing field, including `entry_date`, remains unchanged. New PDFs/page/API distinguish meeting date from entry date. Import of older organization archives derives only their missing meeting date through the same valid source relationship. Downgrade restores the prior trigger and removes the new column only while every date is exactly reconstructible from its valid source; otherwise repair forward. |
| 0168 (parent 0167) | Adds only column-level UPDATE of `special_levy.resolution_id` behind the existing scope/source predicates and a guard allowing one null-to-adopted same-property reference. All other header fields and allocation rows remain immutable. Existing rows are not rewritten; historical archive/restore INSERT compatibility remains intact, while ordinary service/API creation requires an adopted reference. Downgrade restores the exact prior guard and removes the UPDATE policy/grant, retaining all existing references and evidence. |
| 0169 (parent 0168) | Adds a shared commercial preallocation per confirmed cost position with percent or fixed amount and required reason. Forced RLS follows the source cost; source authority, organization lifecycle and computation evidence guards apply. Changing or removing a rule after an active finalized tenant statement uses the source is refused. Existing costs, statements and digests are not rewritten. Populated rules or snapshots prevent downgrade. |
| 0170 (parent 0169) | Widens only `settlement_line.note` from `varchar(500)` to `text` so accepted 2,000-character commercial reasons and their explanation persist in full. Existing values, nulls, snapshots, hashes and PDF rendering remain unchanged. Upgrade and downgrade take the table type-change lock with NOWAIT. Downgrade refuses any stored note longer than 500 characters before narrowing; no truncation or row rewriting. |
| 0171 (parent 0170) | Adds a nullable organization-bound existing-cost link to bank lines, outgoing/status/property/scope and exact coverage guards, immutable financial bank evidence and source-filtered remaining coverage. Linked bank lines inherit the retained cost deadline without becoming personal-retention roots. Existing costs, payments and reconciliation totals are unchanged. Downgrade refuses populated cost assignments. |
| 0172 (parent 0171) | Derives bank coverage across ordinary cost corrections and adds an organization-bound explicit successor for reviewed allocation corrections. The successor total, property and accounting scope are checked under the financial input lock. Bank lines, audit history and original cost links stay intact. Upgrade refuses already covered historical reviewed costs with no explicit lineage. Downgrade restores the previous functions and refuses if coverage is inherited from a superseded cost or an explicit successor is retained. |
| 0173 (parent 0172) | Prevents rejection of corrections carrying bank coverage and permits released reserve drafts to retain their cancellation evidence when the debit covers an existing cost. Upgrade refuses a retained rejected bank-covered correction, preserving the original evidence for repair. Downgrade restores the previous guards without rewriting rows. Both directions acquire the affected table locks with NOWAIT. |
| 0174 (parent 0173) | Adds organization-owned dunning settings with forced RLS and a read-only statutory base-rate catalog. Keeps issued notices and their frozen amounts. Downgrade refuses saved settings, retained segmented interest, or notices with the organization-policy PDF format. This includes interest-free notices created with the defaults. |
| 0175 (parent 0174) | Adds user-owned `design_theme` (`klar` or `warm`) with a server default of `klar` for existing and new users. Login/session responses, memberships and business data retain their existing shape. Downgrade locks the user table and refuses while any non-default selection exists. Default-only downgrade removes the column. |
| 0176 (parent 0175) | Records the optional advance mode on original leases and dated rates. Existing rows keep their prior interpretation with a null mode. Downgrade refuses saved explicit modes. |
| 0177 (parent 0176) | Freezes original advance mode when any booking or finalized statement exists, including when the writer cannot read the associated books. Indexes booked-payment audit lookups. Downgrade removes the guard and index and retains existing records. |
| 0178 (parent 0177) | Adds encrypted organization AI settings under RLS and serialized tenant monthly accounting. Extends safe pass metadata with `default` for an omitted reasoning parameter. Downgrade refuses existing settings or passes using the new metadata value. |
| 0179 (parent 0178) | Adds compatible API destinations and provider selection without changing existing encrypted keys. Runtime reservations distinguish provider origins. Downgrade refuses configured non-OpenAI destinations. |
| 0180 (parent 0179) | Adds a nullable administrator request timeout per configured provider endpoint (1–3600 seconds). Existing settings keep their function defaults; compatible endpoints default to 180 seconds. Downgrade refuses explicit configured timeouts. |
| 0181 (parent 0180) | Allows `RESERVE_SOLL` owner statement lines for the planned reserve contribution. Existing finalized statements remain unchanged; downgrade explicitly refuses retained `RESERVE_SOLL` rows with "Retain planned reserve statement evidence; populated downgrade refused" before changing the CHECK; without those rows it restores the prior line types. |
| 0182 (parent 0181) | Adds a trigger on `settlement_run` that refuses a non-identical overlap between a new or moved lease run and another active run of the same lease and type that belongs to a different accounting scope, including runs the acting user cannot read (a legacy run without a scope counts as its own context; row security off, no row data returned, per-lease advisory lock). Identical bounds, superseded runs, runs of one scope and runs without a lease are unaffected. Also adds the integer-only `financial_property_settlement_start_month(org, property)` reader (current organization and live member only, `app_rw` execute). No rows are read or rewritten, so existing overlaps are retained. Downgrade drops the trigger and both functions. |
| 0183 (parent 0182) | Makes the sign-in address globally unique across organizations with a unique index on `lower(btrim(email))`; the per-organization canonical expression index it subsumes is dropped. No rows are rewritten. Upgrade refuses pre-existing cross-organization duplicates by naming a bounded sample of canonical addresses and never rewrites rows; resolve them by hand before the upgrade as described in [Migration 0183: duplicate sign-in addresses](#migration-0183-duplicate-sign-in-addresses); downgrade restores the 0027 per-organization canonical index exactly. Grants `app_rw` EXECUTE on the existing definer lookup `signup_email_registered(text)` (0144), so the runtime import can keep archived placeholders off live addresses without a global read grant; downgrade takes the grant back. Revision 0244 withdraws this grant again and gives the import the administrator-bound `signin_address_taken(uuid,text)` instead. |
| 0184 (parent 0183) | Adds the tenant-scoped `user_invitation` table (RLS, hashed single-use tokens, audit) and the `accept_user_invitation` definer that creates user and membership at acceptance; invitation rows are excluded from import admission and the retention catalog classifies them for erasure; finished invitations (accepted, revoked or expired) can be deleted seven days after they finished by the shared `cleanup_password_reset_requests` run (at most 100 invitations per run), which the app starts after each invitation an administrator creates and after every 100th password-reset request per web process; there is no scheduled worker. The revision also lets that cleanup delete (only DELETE) invitation rows of an organization in its erasure period through `organization_lifecycle_guard`, as it already does for reset requests; invitation inserts and updates stay refused. Downgrade refuses retained invitation rows with "Cannot discard retained invitation state" and restores the previous catalog, admission, cleanup and guard bodies. |
| 0185 (parent 0184) | Adds two nullable version columns to `signup_request` and the new definer `request_signup_assented` storing them; the hosted sign-up API refuses a request without both current versions before any state or mail. Adds the tenant-scoped `legal_document_assent` table (RLS read-only for the runtime, composite user key, lifecycle guard) recording terms and AV-Vertrag version, time and administrator; a trigger on `signup_request` DELETE writes both rows in the provisioning transaction (identified by the administrator created in the same transaction), so the 0144 definer remains byte-identical for rehearsals. The retention catalog classifies the table as retained contract-conclusion evidence and excludes it from import admission; the import accepts archives carrying the entity but never restores its rows (they are evidence the installation collected at its own sign-up), and the runtime EXECUTE on the legacy four-argument `request_signup` is revoked (0144's own upgrade re-grants it, so rehearsals lift the grant around the roundtrip). Downgrade re-grants `request_signup` and drops the trigger, the new definer, the table and the columns; it refuses retained assent rows with "Cannot discard retained assent state". 0144's `request_signup(text×4)` stays as the rehearsed accepted source. |

| 0186 (parent 0185) | Adds the tenant-scoped `organization_ai_confirmation` table recording the organization's provider confirmation (confirmer, time, text version and the provider or base-URL destination) before its own AI key is stored or replaced; storing or replacing the key without the confirmation is refused with a structured code, and a stored key without a matching confirmation stays unused because the AI entry points resolve effective settings through the confirmation check. Removing the key ends the instruction and keeps the record; destination changes join the `ai_settings.updated` audit diff. The runtime reads and writes confirmations through RLS like the settings row; the table is excluded from import admission and its rows are export-only evidence that an archive can carry but never plant back; the retention catalog erases it with the organization. Downgrade refuses populated rows with "Cannot discard recorded AI provider confirmations". 0185 stays as the rehearsed accepted source. |
| 0187 (accepted source; parent 0186) | Grants the worker role `EXECUTE` on the 0144 definer `cleanup_signup_requests()` so the always-deployed hosted declaration worker deletes never-confirmed sign-up requests on its own bounded cadence (at most once every 60 seconds per worker, `lock_timeout` 100 ms, `statement_timeout` 1 s) without sign-up traffic; the function takes no input and deletes only `signup_request` rows expired more than seven days, so the 0144 `app_rw` boundary moves for exactly this one function and the grant states the authorization independent of role inheritance. Downgrade revokes the grant. 0186 stays as the rehearsed accepted source. |
| 0188 (accepted source; parent 0187) | Adds the tenant-scoped `user_second_factor` and `user_recovery_code` tables of the staff-account second factor (issue #208): the TOTP secret is stored Fernet-encrypted (domain-separated like the AI key), recovery codes only as keyed hashes; RLS restricts a factor and its codes to their user with no admin read or direct-delete path, the audited reset runs through the definer `reset_second_factor(org,target)` that requires the interactive `app_rw` session (the 0147 `session_user` guard) and re-verifies the active OWNER_ADMIN actor and the target's organization (a deactivated target is allowed), the rows bind `(organization_id,user_id)` to the user like 0145, and a transaction-local GUC names the reset account to the 0138 trigger so the hosted reset advances exactly that user's `session_version` and ends the target's sessions. The retention catalog classifies both tables as deleted with the organization, and the 0147 import admission ignores both (every hosted staff account has a factor, so they must not make an organization non-empty for archive import; like invitations, assents and confirmations); a populated downgrade refuses to discard retained second-factor state and restores the 0138 trigger body. 0187 stays as the rehearsed accepted source. |
| 0189 (accepted source; parent 0188) | Lets the writes of second-factor enrolment, its confirmation and sign-in pass the 0147 lifecycle guard while the organization is in the cooling-off period of its deletion (issue #659): the guard body is replaced, not edited, and exempts only INSERT and UPDATE on `user_second_factor` (secret, confirmation, `last_totp_step`) and INSERT, UPDATE and DELETE on `user_recovery_code` (the new set, `used_at`, the old set replaced at confirmation), and only while the deletion is in `cooling_off`. A DELETE on `user_second_factor`, the factor reset, stays refused in cooling-off, every other table stays read-only, and after the erasure both tables are refused like every other table. An account whose factor was reset can therefore enrol again, which cancelling the deletion needs in hosted mode, and an account with a factor can sign in. Downgrade restores the previous guard body exactly and needs no data check. 0188 stays as the rehearsed accepted source. |
| 0190 (accepted source; parent 0189) | Lets a mistaken `mea_share` or start date of an `ownership_history` row be corrected without rewriting it (issue #668): adds the nullable `corrected_at` and `corrected_by` (composite foreign key to `"user"(organization_id,id)`, both set or both NULL) to the row that is corrected, and the API inserts a replacement row with the corrected values. The `excl_ownership_no_overlap` constraint of 0003 becomes a partial exclusion over rows with `corrected_at IS NULL`, so a replacement for the same person can coexist with the corrected row; every calculation reads only uncorrected rows, and the four SQL functions that decide on the dates of an ownership row are replaced with bodies that skip corrected rows: `reserve_contribution_headroom` (0149), `validate_sev_owner` (0033), `payment_computation_context_valid` (0036) and `validate_dunning_context` (0039, extended by 0128 and 0163); the downgrade restores each exact old body. Existing rows are untouched and uncorrected. Downgrade refuses while a corrected row exists ("Cannot discard corrected ownership rows"), because the old schema would count the mistaken row again. 0189 stays as the rehearsed accepted source. |
| 0191 (accepted source; parent 0190) | Lets the allocation of a special levy follow the owners of its due date (issue #681) without rewriting a row: adds the append-only `special_levy_allocation_supersession` table (allocation, organization, `superseded_by` with a composite foreign key to `"user"(organization_id,id)`, `superseded_at`, the superseding transaction), RLS-forced like the allocation, `app_rw` may only SELECT and INSERT, and a guard refuses UPDATE and DELETE. A row counts when it has no marker. The allocation gains the nullable `creation_xid` (set by the guard) and a unique key `(organization_id,id)`; the unique key `(levy, unit, owner)` is replaced by the deferred check, because a sale and a buy-back give one owner two rows over time. The 0127 guard now accepts a new allocation row for an existing levy only in the transaction that supersedes rows of the same levy and unit and only for an uncorrected ownership row. The deferred check sums the counting rows to the levy amount, refuses two counting rows of one owner and unit, keeps for every unit a transaction supersedes rows of the exact amount the unit had, and checks at commit that every row written in the transaction names an owner of the due date, also one superseded at once (the row-level ownership check of 0127 moves there; only while the levy itself is created or restored in the transaction may a superseded row keep an ownership row that has ended, which is what lets an organization archive restore one). The marker's `superseded_at` is forced to the transaction time unless the levy is created in the transaction. The definer `special_levy_unit_allocations(org,unit)` shows the counting rows that name a unit of the caller's organization even when the actor may not read the levy, so that only a levy that would actually move through an ownership write can refuse it. Existing rows are untouched and no marker is created. A levy that is already allocated to a seller is not rewritten (the annual settlement refuses it); any later write to that unit's ownership history runs the move, also a `PATCH` with an unchanged end date, and moves it when the owners or shares of the due date differ. Downgrade refuses while a marker exists ("Cannot discard superseded special levy allocations") and restores the 0168 guard text, the 0127 total check and the unique key. 0190 stays as the rehearsed accepted source. |
| 0192 (accepted source; parent 0191) | Makes the reversal link of a booked payment immutable once set (issue #688): replaces only the function `trg_payment_immutability()` of 0018 (the trigger is unchanged). On a booked row `reversed_by_id` may now change only from NULL to the id of a booked payment of the same organization whose `reverses_id` is the row's id (`PaymentService.reverse_payment` and the organization import set it exactly so, after the Storno is inserted booked); re-pointing it, clearing it and any other target are refused with a `GoBD: ...` exception like the function's other refusals, and every other check keeps its behaviour. The function now runs with the owner's rights, `search_path=pg_catalog,pg_temp` and row security off, so the lookup of the Storno does not depend on what the acting role may read; it compares the organization of both rows itself. `EXECUTE` is revoked from PUBLIC (a trigger fires without it), so the runtime role cannot attach the function to a table of its own to learn which payment is the Storno of which in another organization. No row is read or rewritten by the migration, and rows already linked unchanged stay as they are (a link that was forged before this revision is not detected or repaired). Downgrade restores the 0018 function exactly (body, invoker rights, no settings, `EXECUTE` for PUBLIC again) and needs no data check. 0191 stays as the rehearsed accepted source. |
| 0193 (accepted source; parent 0192) | Limits the refusal of a special levy for an unscoped read to what classified data refuses (issue #739): adds the overload `report_scope_source_access(org, sphere, capability, lease, owner)` next to the three-argument function of 0127, which stays as it is for every caller that names neither (the organization-wide overviews, exports, SEPA, the policies of 0075). For an unscoped read that names exactly one lease or one owner, the overload answers as the function did before 0127 when none of the properties that lease or owner touches has classified finance (`property_has_classified_finance`, which counts the levy's property); the properties are resolved inside the function from the row ids, only among rows of the caller's organization (lease: its unit; owner: the units of its ownership entries that were not corrected, its payments, the lines of its plans, its levy allocations), so an unknown id or one of another organization concerns no property. In every other case it is the three-argument function. The overload has the same attributes (definer rights, `search_path=pg_catalog,pg_temp`, row security off, `EXECUTE` revoked from PUBLIC and granted to `app_rw`). No row is read or rewritten by the migration and no data can be lost: downgrade drops the overload and needs no data check. 0192 stays as the accepted source. |
| 0194 (accepted source; parent 0193) | The debt of a lease counts every booked payment of that lease for the period, whichever accounting scope's account received it (issue #803): adds the function `lease_payments_outside_scope(org, lease, listed)`. A rent statement of one scope used to count the lease's full rent as owed but only the payments row security let that scope read, so two rental scopes that cover one lease each showed the other scope's payments as unpaid. The function returns the booked payments of the one lease the request names that the caller did not read (`listed` holds the ids it did read, so none counts twice): type, direction, amount, assigned month, value date and booking time, never an id, account, counterparty, text or scope. It answers only where the statement is admitted: for the caller's organization and where `payment_computation_context_valid` (0036) accepts the lease, which for a selected scope also asks for the caller's live `read` grant, a scope whose financial inputs are classified and a lease whose unit the scope covers, so an unknown id, a lease of another organization, a lease outside the selected scope and a caller without a grant get no rows. The function has definer rights, `search_path=pg_catalog,pg_temp`, row security off, `EXECUTE` revoked from PUBLIC and granted to `app_rw`. No row is read or rewritten by the migration and no data can be lost: downgrade drops the function and needs no data check; the statement then counts only the payments of the selected scope again. Existing payments, scope bindings and statements of single-scope leases are unchanged. 0193 stays as the accepted source. |
| 0195 (accepted source; parent 0194) | The organization import restores a dunning notice that another user prepared, with the archived preparer as its preparer (issue #694, ADR 0016): replaces only the function `protect_dunning_context()` of 0039 (`CREATE OR REPLACE`; definer rights, `search_path=pg_catalog,pg_temp`, both advisory locks and the ACL stay). Its condition that `created_by` of a new context is the signed-in user gets one alternative: the transaction-local setting `app.organization_import_dunning_context`, which only the import sets around the insert of one context, names this context's notice and its `created_by`, and `created_by` is an inactive account of the same organization with the unusable password `!` (the placeholder the import writes for an archived user; a colleague deactivated in the user list keeps their password and is none). Every other condition stays for the signed-in user (organization, selected scope, live `prepare` grant, a context that precedes its notice), and a context stays immutable (UPDATE and DELETE are refused, setting or not). No row is read or rewritten by the migration and no data can be lost: downgrade restores the text of 0039 and needs no data check; an import then refuses a notice another user prepared again at `dunning_scope_context`. Existing contexts and notices are unchanged. 0194 stays as the accepted source. |
| 0196 (accepted source; parent 0195) | Two model roles and the reading stage's persistence (issue #499, ADR 0017). Adds the nullable `organization_ai_settings.document_model`, the organization's document reading model (the existing `model` stays the extraction and property Q&A model), the nullable `declaration_extraction_run.document_model_name` (the reading model a run used beside `model_name`) and the table `declaration_page_reading` (the transcript of every page the reading model finished, so that a resumed import neither reads nor pays for it again): forced row-level security, composite foreign keys to the import's document with cascade, insert and delete only by the worker role with each insert fenced to the live lease by the worker effect receipt, `SELECT, INSERT, DELETE` granted to `app_rw` and nothing to `app_worker` or `app_review` (the retention catalog classifies the table `delete`). Two installed functions change: the ledger validator `declaration_import_pass_safe_metadata_is_valid` accepts the pass id `read_page`, and `organization_ai_monthly_usage` holds a RUNNING run at its cap when its extraction model or its reading model is priced (it asked only for the extraction model). No existing row is read or rewritten: `document_model` is NULL for every organization after the upgrade and is never filled in on an administrator's behalf, so the declaration import refuses to run (`DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING`) until an administrator chooses a reading model, while uploaded originals stay. Downgrade refuses while any organization has chosen a reading model ("Configured document reading models require this release") and while a reading pass record exists ("Reading pass records require this release"); otherwise it restores both functions, drops the table and the two columns. The transcripts are working data that the older runtime cannot use: a resumed job reads its pages again. They are kept as long as the import's documents (until the organization is erased) and are not part of the organization export, so after a restore the evidence re-check of a scanned import is unavailable. 0195 stays as the accepted source. |
| 0197 (accepted source; parent 0196) | The metering ledger of the model-assisted invoice path (issue #500, ADR 0017). Adds the table `invoice_model_call`: one row per model request of an unstructured invoice (its attempt, its stage `read_page` or `extract_invoice`, the page it read, the model that served it, the reservation made before the request and, once it finished, the usage it consumed and the stable code of a failure): forced row-level security, a composite foreign key to the invoice attempt, rows inserted and settled only by the worker role (a trigger lets a RESERVED row become SETTLED once and change nothing else), `SELECT, INSERT, UPDATE, DELETE` granted to `app_rw` and nothing to `app_worker` or `app_review` (the retention catalog classifies the table `delete`); it is not part of the organization export. Three installed definitions change: `organization_ai_monthly_usage` adds the table as a third charge (a RESERVED call counts at its reservation, a SETTLED call at its consumed cost), the CHECK `extraction_revision_typed_attempt` and the function `record_invoice_extraction_revision` accept the processor version `invoice-model-v1` beside `invoice-local-v1` for an invoice attempt (the intake version is untouched); the same function also accepts the optional tenth key `vendor_iban` of an invoice proposal (a string of IBAN shape or null) and a certainty of that key, and the inbox's function stays as it was. No row is read or rewritten and nothing is sent anywhere because of the upgrade: whether an organization's unstructured invoices reach its provider stays governed by its own AI import switch, confirmed key and models. Downgrade refuses while a call record exists ("Invoice model call records require this release") and while a `invoice-model-v1` proposal or attempt exists ("Model-read invoice proposals require this release"); otherwise it restores the three definitions and drops the table. 0196 stays as the accepted source. |
| 0198 (accepted source; parent 0197) | The inbox reads and extracts through the organization's two models (issue #501, ADR 0017). The model call ledger `invoice_model_call` serves the inbox as well: a row belongs to an invoice attempt or to an inbox extraction attempt (new column `intake_attempt_id`, exactly one of the two, composite foreign key, same forced row-level security, worker-only insert and settle-once guard; the monthly total already sums the whole table, no DELETE trigger is added). A document of an original of more than one page waits until a person has decided how the original divides: the job status gains `awaiting_split` (CHECK extended); `intake_split_state` (internal, no role may call it) says for one logical document whether that decision is made (`decided`: a single page, or the latest confirmed source partition lists it; `awaiting`: no partition is confirmed; `excluded`: the latest partition leaves it out); `hold_intake_extraction` (worker role) parks a claimed job that is not `decided` (`awaiting_split` with the reason `awaiting_split` or `not_in_split`) and queues it again when the decision was made after the claim. Other new functions: `renew_intake_extraction` (extends the lease of a live claim before every paid request, re-checks the initiator and is true only while the attempt holds the fence and its document is still part of the decision) and `intake_model_usage` (the ledger rows of one logical document over all its attempts for the people who may read it). Changed functions: `intake_extraction_context` carries `split_state`; `review_source_partition` queues the parked documents a confirmed partition lists and marks the other parked ones `not_in_split`; `intake_batch_status` counts a parked job as neither active nor failed (stage `split`); `complete_intake_extraction` accepts the processor version `intake-model-v1`, the optional tenth proposal key `vendor_iban`, the page method `reading_model` and a blank page, and `field_evidence` accepts the method `reading_model` for a located field. The limit of three attempts counts only the attempts that made a provider request: `intake_attempts_used` (internal) counts an attempt when the ledger holds a request of it that left the host (not settled as `PROVIDER_REQUEST_NOT_SENT`) or when its lease ran out, and `claim_intake_extraction`, `retry_intake_extraction` and `intake_extraction_status` read it, so a park, a refusal before the first request and an unreachable provider use none of the three (a retry stays the user's act); the claims of a job are numbered without end, so the CHECKs `intake_extraction_job_attempt_number_check` and `intake_extraction_attempt_attempt_number_check` no longer end at three. No row is read or rewritten and nothing is sent because of the upgrade. `downgrade()` refuses while a ledger row of an inbox attempt, an `intake-model-v1` proposal, located evidence of a model-read page or a document claimed more than three times exists; it queues every parked job again, restores the older function texts and the older CHECKs and drops the new functions and the status. |
| 0199 (accepted source; parent 0198) | Lets a property without classified finance and without an accounting scope be read without a scope while the organization holds a special levy (issue #816): replaces the five-argument function `report_scope_source_access(org, sphere, capability, lease, owner)` of 0193 by one with a sixth argument, `property uuid DEFAULT NULL`, the one property an unscoped read concerns (the annual overview `GET /api/reports/property-year` and the readers that share it, the matching of the bank transactions of an unscoped bank account). For an unscoped read that names that property alone, the function answers as it did before 0127 when the property has no classified finance (`property_has_classified_finance`, which counts the levy's property) and no `accounting_scope` of its own; in every other case it is what the five-argument function was: a lease or an owner as 0193 resolves it, and otherwise the three-argument function of 0127, which stays as it is for the organization-wide overviews, exports, SEPA, the levy's own property, a property with classified finance or a scope, a read that names two subjects and every read of a scope. A caller that names no property (`DunningScopeService`) is unchanged through the default. The function has the same attributes (definer rights, `search_path=pg_catalog,pg_temp`, row security off, `EXECUTE` revoked from PUBLIC and granted to `app_rw`). No row is read or rewritten by the migration and no data can be lost: downgrade drops the six-argument function and creates the five-argument one of 0193 again and needs no data check. A runtime of 0198 keeps calling the function with five arguments, which the default serves; it then refuses the unscoped annual overview and bank matching of such a property again while a levy exists. 0198 stays as the accepted source. |
| 0200 (accepted source; parent 0199) | The organization import restores a scope binding that another user reviewed, with the archived reviewer as its reviewer (issue #716, ADR 0016): adds the function `import_restores_scope_binding(binding, org, reviewer)` (definer rights, `search_path=pg_catalog,pg_temp`, `EXECUTE` revoked from PUBLIC and granted to `app_rw`) and replaces only the insert policy `scope_insert` of `accounting_scope_binding` (`ALTER POLICY`; command, roles and every other policy stay). Its condition that `reviewed_by` of a new binding is the signed-in user gets one alternative: the transaction-local setting `app.organization_import_scope_binding`, which only the import sets around the insert of one binding, names this binding and its `reviewed_by`, `reviewed_by` is an inactive account of the same organization with the unusable password `!` (the placeholder the import writes for an archived user; a colleague deactivated in the user list keeps their password and is none), and the signed-in user is an active administrator of the organization. A missing, empty or malformed setting, or one of another shape, is false and never raises. Every other condition of the policy stays for the signed-in user (organization, live `prepare` grant on the scope, origin `REVIEWED`), and a binding stays immutable (no UPDATE or DELETE grant, the evidence trigger). No row is read or rewritten by the migration and no data can be lost: downgrade restores the text of the policy of 0032 and drops the function and needs no data check; an import then refuses a binding another user reviewed again at `accounting_scope_binding`. Existing bindings are unchanged. 0199 stays as the accepted source. |
| 0201 (accepted source; parent 0200) | The organization import restores a contact data domain and a grant that another administrator made, with the archived creator and grantor (issue #817, ADR 0016): adds the function `import_restores_person_data(kind, row, org, actor)` (definer rights, `search_path=pg_catalog,pg_temp`, `row_security=off`, `EXECUTE` revoked from PUBLIC and granted to nobody else: only the trigger function, which runs with its owner's rights, calls it) and replaces only the trigger function `protect_person_data_setup()` of 0068 (`CREATE OR REPLACE`; definer rights, search path, owner, ACL and both triggers stay). Its condition that `created_by` of a new `person_data_domain` (`granted_by` of a new `person_data_grant`) is the signed-in user gets one alternative each: the transaction-local setting `app.organization_import_person_data_domain` (`domain_id`, `created_by`) or `app.organization_import_person_data_grant` (`grant_id`, `granted_by`), which only the import sets around the insert of one row, names this row and its actor, the actor is an inactive account of the same organization with the unusable password `!` (the placeholder the import writes for an archived user; a colleague deactivated in the user list keeps their password and is none), and the signed-in user is an active administrator of the organization. A missing, empty or malformed setting, or one of another shape, is false and never raises. Every other condition of the trigger stays (organization, active administrator, and for a grant an unrevoked grant for an active member), and UPDATE and DELETE stay as they were. No row is read or rewritten by the migration and no data can be lost: downgrade restores the text of 0068 and drops the function and needs no data check; an import then refuses a domain or a grant another administrator made again at `person_data_domain`. Existing rows are unchanged. 0200 stays as an accepted source. |
| 0202 (accepted source; parent 0201) | The organization import restores a contact data grant as the archive has it (issue #851, ADR 0016): a grant to a member who is a placeholder after the import (a clerk), a revoked grant and a grant whose expiry has passed, which the trigger refused at `person_data_grant`. Replaces only the function `import_restores_person_data(kind, row, org, actor)` of 0201 and the trigger function `protect_person_data_setup()` (`CREATE OR REPLACE`; definer rights, search path, `row_security`, owner, ACL and both triggers stay; the check stays executable by its owner only). The setting `app.organization_import_person_data_grant`, which only the import sets around the insert of one row, now names the grant, its grantor and its grantee (`grant_id`, `granted_by`, `user_id`) and is set for every grant. The check gets two kinds beside `domain` and `grant`: `grantee` (the setting names this grant and this grantee, the grantee is an inactive account of the same organization with the unusable password `!`, and the signed-in user is an active administrator) and `history` (the setting names this grant and the signed-in user is an active administrator). The trigger's conditions "the grantee is an active member", "the insert is unrevoked" and "`created_at` is stamped with the clock" get exactly one alternative each, for the named row only: a placeholder grantee, a revocation (`revoked_at`, `revoked_by`) and the archived `created_at`, which keeps the table's `expires_at > created_at` true for a grant whose expiry has passed (the table is unchanged). A missing, empty or malformed setting is false and never raises. A grant the import does not name is checked and stamped exactly as before, and UPDATE and DELETE stay as they were. The access function `has_person_data_capability` is untouched, so a grant to a placeholder gives no access until an administrator reactivates the account, and a revoked or expired grant gives none. No row is read or rewritten by the migration and no data can be lost: downgrade restores the text of 0201 and needs no data check; an import then refuses these grants again at `person_data_grant`. Existing rows are unchanged. 0201 stays as an accepted source. |
| 0203 (accepted source; parent 0202) | The level of a tenant notice counts the demands of a lease across its accounting scopes (issue #818, owner decision of 2026-11-22): adds the function `lease_item_demand_count(org, lease, item_vars)`. Since #803 two rental scopes that cover one lease show the same open months, but the level of a notice counted only the notices of the selected scope, because row security hides the notices of every other scope, so each scope could send a first-level reminder without a fee for months the other scope had already demanded. The function takes the items the new notice would demand (`item_vars`, an array of the variables of the matching rule: type, year, month, due date, joint advance) and returns one integer: how often the most often demanded of them was already demanded in an issued, not cancelled notice that belongs to the lease through its scope context, whichever scope that is, each notice once. It returns no notice id, scope, date or text. It answers only where the statement itself is admitted: for the caller's organization and where `payment_computation_context_valid` (0036) accepts the lease, which for a selected scope also asks for the caller's live `read` grant, a scope whose financial inputs are classified and a lease whose unit the scope covers, so an unknown id, a lease of another organization, a lease outside the selected scope and a caller without a grant get 0. The function has definer rights, `search_path=pg_catalog,pg_temp`, row security off, `EXECUTE` revoked from PUBLIC and granted to `app_rw`. No row is read or rewritten by the migration and no data can be lost: downgrade drops the function and needs no data check; a scope's notice then counts only the notices of its own scope again. Existing notices, levels and fees are unchanged. 0202 stays as an accepted source. |
| 0204 (accepted source; parent 0203) | An index for the read of a user's open imports, the Meldungen of the application frame (issue #871): adds `ix_declaration_import_org_initiator_status` on `declaration_import (organization_id, initiated_by, status)`. `GET /api/meldungen` runs on every navigation of every user and reads the imports of one organization that one user started and that have an open status; the table had no index on `initiated_by`, so the read took every import of the organization and its cost grew with every import ever created. The index is not partial: which statuses are open is decided in one place (`MELDUNG_STATES` in `declarations/progress.py`) and a predicate would restate that list in SQL. The migration takes `LOCK TABLE public.declaration_import IN SHARE MODE NOWAIT` (contention aborts the upgrade; writers of the table wait for the build only, readers do not) and builds the index inside the migration transaction, as every revision here builds its indexes; it is not built `CONCURRENTLY`. No row is read or changed and no data can be lost: downgrade drops the index and needs no data check. 0203 stays as an accepted source. |
| 0205 (accepted source; parent 0204) | One read of what the files of a user's Posteingang batches are doing, for the Meldungen of the application frame (issue #872): adds the function `intake_batch_progress(org, take)`, which answers for the caller's newest `take` batches in one statement with the number of their files in each state (`status` and `stage` as `intake_batch_status` gives a file, the reason code of a failure, a count and, for a failed state, when a file of it last failed: the `updated_at` of its job or the `finished_at` of its delivery) and names no file, error text or document. The intake tables are private to `app_rw`, so `GET /api/meldungen` cannot select from them, and `intake_batch_status` walks the files of one batch and queries three tables for each, while the frame asks on every navigation. The function takes the organization and the user from the session's tenant context and raises for another organization, returns only batches the caller uploaded and may read (a batch of a scope the caller may no longer read is left out, as in the Posteingang's list) and an empty answer for a caller without a membership. No table, column, index or row changes: the newest batches come from `ix_intake_batch_owner` and the files from the keys `intake_batch_status` uses. `downgrade()` drops the function and needs no data check; the 0204 runtime does not call it. 0204 stays as an accepted source. |
| 0206 (accepted source; parent 0205) | The reversal links of a payment carry the organization in their key (issue #718): replaces the plain self-references `fk_payment_reverses_id_payment` and `fk_payment_reversed_by_id_payment` (0016, both `REFERENCES payment(id)`) with `fk_payment_reverses_id_tenant` on `(organization_id, reverses_id)` and `fk_payment_reversed_by_id_tenant` on `(organization_id, reversed_by_id)`, both `REFERENCES payment(organization_id, id)` (the unique key `uq_reserve_payment_org` of 0149) with `ON DELETE RESTRICT`, not deferrable and `MATCH SIMPLE` like the keys they replace, so a payment without a reversal link stays valid. Foreign key checks run without row-level security, so a statement of the runtime role under one organization could insert a payment naming a payment of another organization in `reverses_id` or `reversed_by_id`: accepted when the id existed, refused when it did not, an existence probe for foreign payment ids; the application never wrote such a row, the database now refuses it with SQLSTATE 23503 whether the id exists or not. The upgrade refuses, naming the number of rows (the error's hint carries the query that lists them), when an existing payment names a payment of another organization (`Cannot upgrade 0206`): such a row is not repaired, so the operator decides what it is and re-runs. It locks `payment` `ACCESS EXCLUSIVE ... NOWAIT` first like the revisions that change a table (contention aborts the upgrade); the keys are added validated, not `NOT VALID`, because the whole upgrade is one transaction and the lock lasts until it commits either way. No row changes, no column and no index. `downgrade()` restores the two simple keys with their names and definition and needs no data check; the 0205 runtime does not depend on the composite keys. 0205 stays as an accepted source. |
| 0207 (accepted source; parent 0206) | The reversal link of a payment is checked on every way a payment becomes booked (issue #720): the rule of 0192 (#717) held only for the UPDATE of a row that was already booked, because `trg_payment_immutability()` fired on UPDATE and DELETE only, so a booked payment could still carry a forged `reversed_by_id` when the link was set before or while the row became booked (inserted as booked, linked as a draft and then booked, or booked and linked in one UPDATE). A booked payment of that kind looks reversed: it drops out of the DATEV export and the dunning and answers 409 to a later reversal. The function now applies one rule at one place: a row that is booked after the statement carries `reversed_by_id` NULL or the id of a booked payment of the same organization whose `reverses_id` is the row's id, with the message and SQLSTATE `P0001` of 0192 (`GoBD: reversed_by_id of booked payment must name its booked Storno`). Re-pointing or clearing a set link on a booked row keeps its own refusal; a draft may carry any link its keys allow until it is booked. Because the keys of 0206 are not deferrable, an insert can name a Storno only when its own statement inserts the Storno ahead of the original; the application and the organization import insert the original unlinked and set the link after the Storno exists, and are unchanged. The revision replaces the function (`CREATE OR REPLACE`: owner, definer rights, `search_path`, `row_security = off` and the ACL, executable by its owner only, stay) and adds the trigger `trg_payment_immutability_insert` (`BEFORE INSERT`, same function); `trg_payment_immutability` (`BEFORE UPDATE OR DELETE`) is not touched, so no DELETE trigger changes and the retention catalog of 0147 sees the same table. It locks `payment` `ACCESS EXCLUSIVE ... NOWAIT` first like the revisions that change a table (contention aborts the upgrade) after running the deferred checks that earlier revisions of the same upgrade queued. No row is read or changed and existing rows are not re-checked: a booked payment with a link made before this revision stays as it is. `downgrade()` drops the INSERT trigger, then restores the function of 0192 exactly; the 0206 runtime does not depend on the check. 0206 stays as an accepted source. |
| 0208 (accepted source; parent 0207) | A booked Storno mirrors the payment it reverses, and only one booked payment reverses a payment (issue #721). `PaymentService.reverse_payment` always writes a Storno that equals its original in the columns it copies (`REVERSAL_COPIED_COLUMNS`) with the opposite direction, and the organization import accepts only such pairs, but the database accepted any booked payment as the Storno of another booked payment (in the direction of its original, for another amount) and several booked payments naming one original: the reversal does not neutralise, a wrong amount in the books. Two rules. The function `trg_payment_immutability()` (replaced with `CREATE OR REPLACE`; owner, definer rights, `search_path`, `row_security = off` and the ACL stay) now requires of a row that is booked after the statement and has `reverses_id` an original that is a booked, other payment of the same organization with the opposite direction and the same value in every copied column (`IS NOT DISTINCT FROM`: NULL equals NULL), refused with SQLSTATE `P0001` (`GoBD: a booked Storno must mirror the payment it reverses`); it is checked on INSERT as booked and on the UPDATE of a draft to booked, the two moments 0207 checks the link, and a draft Storno is not checked until it is booked. The mandate is the one exception: the original has none, or the same one, exactly the pairs the import accepts (the database derives the mandate from the account's scope when a payment is inserted, so a Storno booked after the account was classified may carry a mandate that an older original lacks). The unique index `uq_payment_booked_storno` on `(organization_id, reverses_id)` for booked rows that name an original refuses a second one with SQLSTATE `23505`; a draft is outside it until it is booked. An INSERT of a Storno ahead of its original in one statement, which 0207 let through, is refused now. No trigger is created, dropped or changed, so no DELETE trigger changes and the retention catalog of 0147 sees the same table. The upgrade refuses, naming only the number of rows (the error's hint carries the query that lists the originals), when existing booked payments name an original that another booked payment also names (`Cannot upgrade 0208`): booked rows cannot be edited or deleted, so they are not repaired by the revision; the application never wrote them (a second reversal answers 409, the import validates its pairs), so the operator runs the hint query, decides with the owner of the data what the books say, and re-runs the upgrade; existing rows that do not mirror their original are not re-checked. It locks `payment` `ACCESS EXCLUSIVE ... NOWAIT` first like the revisions that change a table (contention aborts the upgrade) after running the deferred checks that earlier revisions of the same upgrade queued. `downgrade()` drops the index and restores the function of 0207 exactly; the 0207 runtime does not depend on the rules. 0207 stays as an accepted source. |
| 0209 (accepted source; parent 0208) | The original of a booked Storno is no Storno itself (issue #912). Revision 0208 required of a booked payment that names an original (`reverses_id`) that the original is a booked, other payment of the same organization with the opposite direction and the same value in every copied column, but not that the original is not a Storno itself: as the runtime role, a booked payment O, a mirrored booked Storno S linked through `reversed_by_id`, then a booked SS that mirrors S (so it has O's direction and O's amount) with `S.reversed_by_id = SS` were all accepted, and the books showed O as reversed while the three rows summed to O's amount, a wrong amount. The application cannot write it (`reverse_payment` answers 409 for a Storno, the organization import requires an original without `reverses_id`); it takes raw SQL. The function `trg_payment_immutability()` (replaced with `CREATE OR REPLACE`; owner, definer rights, `search_path`, `row_security = off` and the ACL stay) now also requires that the original of a row that is booked after the statement has `reverses_id` NULL, at the two moments 0208 checks the mirror (INSERT as booked and the UPDATE of a draft to booked) and with the same refusal, SQLSTATE `P0001` (`GoBD: a booked Storno must mirror the payment it reverses`); a draft Storno of a Storno may exist and is refused when it is booked. The rest of the function is the text of 0208. No trigger, index, table or column is created, dropped or changed, so no DELETE trigger changes and the retention catalog of 0147 sees the same table. The upgrade refuses, naming only the number of rows (the error's hint carries the query that lists them), when existing booked payments name a booked original that itself names an original (`Cannot upgrade 0209`): booked rows cannot be edited or deleted, so they are not repaired by the revision; the application never wrote them, so the operator runs the hint query, decides with the owner of the data what the books say, and re-runs the upgrade; existing rows that do not mirror their original are not re-checked. It locks `payment` `ACCESS EXCLUSIVE ... NOWAIT` first like the revisions that change a table (contention aborts the upgrade). `downgrade()` restores the function of 0208 exactly; the 0208 runtime does not depend on the rule. 0208 stays as an accepted source. |
| 0210 (accepted source; parent 0209) | A booked payment keeps its id (issue #910). The function `trg_payment_immutability()` compared a fixed list of columns between `OLD` and `NEW` for a booked payment, and `id` was not in it: as the runtime role, `UPDATE payment SET id = gen_random_uuid() WHERE id = <booked>` was accepted for a booked payment that no other row references (the foreign keys to `payment` stop the change only for a referenced row), so the audit trail, exports and documents that name the old id no longer found the payment, and two statements, one that moved a row to a free value and one that moved another row onto the first id, moved a recorded id to another payment's content. The application cannot write it (the organization import inserts payments with the archive's ids and later updates only `reversed_by_id`); it takes raw SQL. The function (replaced with `CREATE OR REPLACE`; owner, definer rights, `search_path`, `row_security = off` and the ACL stay) now refuses the UPDATE of a booked payment that changes `id`, first in the booked UPDATE branch, with the wording of every other frozen column, SQLSTATE `P0001` (`GoBD: Cannot change id on booked payment`); a referenced booked payment, which the foreign keys refused with `23503`, is now refused by the function. A draft's `id` is not checked, nor is the UPDATE that books a draft. The rest of the function is the text of 0209. The rule constrains future updates only, so existing rows are not changed or re-checked and the upgrade needs no preflight. No trigger, index, table or column is created, dropped or changed, so no DELETE trigger changes and the retention catalog of 0147 sees the same table. It locks `payment` `ACCESS EXCLUSIVE ... NOWAIT` first like the revisions that change a table (contention aborts the upgrade). `downgrade()` restores the function of 0209 exactly; the 0209 runtime does not depend on the rule. 0209 stays as an accepted source. |
| 0211 (accepted source; parent 0210) | No role but the owner executes a `SECURITY DEFINER` trigger function (issue #719). Three trigger functions that run with their owner's rights and row security off could be executed by the runtime role: `guard_reserve_ledger()` and `guard_reserve_payment_evidence()` (0149) kept the default ACL, EXECUTE for PUBLIC, and `sepa_identity_guard()` (0133) was granted to `app_rw` by name together with the access helpers of the SEPA policies. A trigger fires without the caller holding EXECUTE and a trigger function cannot be called directly, so the privilege bought only a probe: as the runtime role of organization B, a temporary table with the columns the function reads, the function attached as a trigger and rows that name organization A's ids got an answer that depended on A's rows (a draft settlement run, a new bank movement and a tenant of A were each accepted when real and refused when guessed; one bit per guess). The revision revokes EXECUTE on the three functions from PUBLIC and `app_rw`; creating such a trigger is now refused with SQLSTATE `42501` for a real row and a guess alike. No function, trigger, table, column, index or row changes, so no DELETE trigger changes and the retention catalog of 0147 sees the same tables; the functions keep their owner, definer rights, `search_path` and `row_security = off`, and their triggers keep firing for the runtime role. `downgrade()` grants EXECUTE again to PUBLIC (the two reserve guards) and to `app_rw` (the SEPA guard); Postgres stores a granted default as an explicit ACL equal to the default instead of NULL, so the stored `proacl` of the two reserve guards differs in form, not in grantees. The catalog tests in `backend/tests/test_definer_function_acl.py` fail for any later revision that leaves a definer function executable by PUBLIC or a definer trigger function executable by a runtime role (a `DROP` and `CREATE` resets an ACL, `CREATE OR REPLACE` keeps it). The 0210 runtime does not depend on the revoke; 0210 stays as an accepted source. |
| 0212 (accepted source; parent 0211) | The attempts of an invoice are numbered without end (issue #860). The CHECK `invoice_attempt_budget` (`attempt_no BETWEEN 1 AND 3`, 0030; named `ck_invoice_processing_attempt_invoice_attempt_budget` by the naming convention) held an original to three attempt rows, so an attempt that sent no request (the provider was unreachable, the AI was not set up, a confirmation, model or key was missing) used one of the three attempts and „Verarbeitung erneut starten“ ended after three such starts. The limit bounds paid work, so the service now counts the attempts of an original that sent a request to a provider or whose worker was lost (`InvoiceProcessingRepository.attempts_used`, the rule the inbox got in 0198) and refuses the restart and the takeover of a lost worker at three. The revision replaces the CHECK by `ck_invoice_processing_attempt_positive_attempt_no` (`attempt_no >= 1`); a row stays unique per organization, document and number (`uq_invoice_processing_attempt`) and immutable (0035). The upgrade finds the old check by its definition and aborts when none exists. Existing rows satisfy the new condition: nothing is read, rewritten or sent because of the upgrade, and no function, trigger, index or column is created, dropped or changed, so no DELETE trigger changes and the retention catalog of 0147 sees the same table. It locks `invoice_processing_attempt` `ACCESS EXCLUSIVE ... NOWAIT` first (contention aborts the upgrade). `downgrade()` locks the same way and refuses, naming only the number of rows (`Cannot downgrade 0212: invoice processing attempts numbered beyond the third exist (count: N); ...`), while a row is numbered beyond the third, because the older release numbers its attempts from one to three and counts every row against the limit; otherwise it restores the CHECK `attempt_no BETWEEN 1 AND 3` as `ck_invoice_processing_attempt_invoice_attempt_budget`. The 0211 runtime does not depend on the new schema: it writes attempt numbers one to three at most and refuses the restart of an original that holds three rows; 0211 stays as an accepted source. |
| 0213 (accepted source; parent 0212) | The sign-up assent trigger records assent only for the delete that provisioning names (issue #744). 0185's `record_signup_assent()` took a `signup_request` DELETE for the provisioning one when a user with the request's address had `created_at >= transaction_timestamp()`; since `user.created_at` is the inserting transaction's `now()`, a same-address user that another transaction committed after the expiry cleanup's transaction began, and before its delete of an old request, received assent rows with that request's versions. `provision_organization()` (0144) now sets the transaction-local setting `app.signup_provisioning` to `<request id>:<organization id>` right before its delete and clears it right after; the trigger records TERMS and AV only when the setting names the request being deleted, for the user with the request's address in the named organization, and refuses ("Signup refused") if that user is missing. Every other delete (expiry cleanup, rehearsals) passes without a row. The runtime roles can set the setting but cannot learn a request id (no privilege on `signup_request`, no definer returns one). Both bodies are patched in place from `pg_get_functiondef`, so owner, definer rights, `search_path`, `row_security = off` and ACL stay; no trigger, table or row changes, so the retention catalog of 0147 sees the same tables. `downgrade()` restores both previous bodies exactly and refuses nothing, because it discards no state. 0220 stays as an accepted source. |
| 0214 (accepted source; parent 0213) | A finalized WEG annual statement links the accepted resolution of the owners' meeting that resolved its Abrechnungsspitze (issue #900). A finalized `settlement_run` is frozen by `trg_settlement_run_immutability`, so the link is the new organization-scoped table `settlement_run_resolution`: one row per statement (`settlement_run_id` is the key), composite foreign keys to `settlement_run` and to `resolution` (which gains `UNIQUE(organization_id,id)`), row-level security (a link is visible with its statement; writing one needs an administrator or clerk with the `approve` capability of the statement's scope who may read the resolution, checked through the invoker function `settlement_run_resolution_readable()`, whose body calls 0066's `property_meeting_access()` so that the policy does not depend on it and 0066's downgrade can still drop it) and the guard `guard_settlement_run_resolution()` (definer, EXECUTE revoked from PUBLIC). The guard accepts only a row of the signed-in organization that names a finalized `WEG_JAHRESABRECHNUNG` and an adopted (`ANGENOMMEN`) resolution of a meeting of the same property whose day is settled (the meeting was held, or the resolution is entered in the Beschluss-Sammlung; the date of a planned meeting can still change, so a resolution of a planned meeting without an entry is refused with the same error), sets `resolution_date` to the date of the resolution's Beschluss-Sammlung entry or, without one, of its meeting, and refuses every UPDATE and DELETE with the same error. Because it refuses DELETE, the retention catalog of 0147 classifies the new table as `retain`; no existing table gains a trigger, and the table has no text column. No existing row changes. `downgrade()` refuses while a link exists and otherwise drops the table, its two functions and the unique constraint. The 0213 runtime does not read the table; 0213 stays as an accepted source. |
| 0215 (accepted source; parent 0214) | Signing out ends the presented session on the server (issue #741). A session cookie is a signed token that stayed valid until its maximum age after the browser dropped it, so a copy of it kept its access. Adds the tenant-scoped `session_revocation` table: one row per signed-out session with the SHA-256 digest of the token's random id (never the token), the user, and the moment the token stops verifying anyway plus a fixed five-minute clock margin; primary key `(organization_id, token_digest)`, composite key to the user (the rows go with the user), row-level security (the runtime role reads the organization's rows, inserts a row only for the current user and deletes only expired rows, so no request path can sign a revoked token back in) and the lifecycle guard trigger. The 0147 lifecycle guard body is replaced, not edited: while the deletion is in `cooling_off` the writes of this table pass, so a user can still sign out and the revocation is recorded; after the erasure it is refused like every table (the application then writes nothing: those sessions are unusable). The 0147 import admission ignores the table (everyone who ever signed out has a row), the retention catalog classifies it `delete` so organization erasure removes the rows, and the organization export leaves it out (it is on the exclusion list of `inventory()` with the other credential tables, so an archive never names it and its import is never refused for it). Session cookies issued from this release carry a random token id; cookies issued before carry none, stay valid until they expire (at most the session maximum age, 7200 s by default; nobody is signed out by the upgrade) and are revoked by the digest of their signed part (payload and timestamp), the same for every text of the cookie that verifies as that token (extra `=` padding and the other values of the signature's last character included). `get_current_user` refuses a revoked session in the statement that already reads the deletion state and the second factor (one primary-key lookup, no round trip); the user's `session_version` is not touched, so the user's other sessions, password-change and deactivation behaviour and the cooling-off rules are unchanged. `downgrade()` refuses while a revocation is live (`0215 downgrade would resurrect signed-out sessions`, since dropping the table would make the signed-out token valid again), discards only expired rows with the table and restores the 0147-owned guard and import-admission bodies exactly. From issue #976 on (no revision) a row is live until its token's issue plus the 30-day ceiling of `session_max_age_seconds` plus the margin, instead of the maximum age in force at the sign-out, so the downgrade refuses for up to 30 days after a sign-out; a larger `session_max_age_seconds` is refused at start-up. The 0214 runtime does not read the table; 0214 stays as an accepted source. Sign-outs made before this build were remembered only for the maximum age of that time plus five minutes, and those rows may already be removed: do not raise `session_max_age_seconds` within 30 days of the upgrade (rotating `session_secret` is not a remedy, see [Rotating the session secret](#rotating-the-session-secret)). |
| 0216 (accepted source; parent 0215) | The advance credit of a Nebenkosten statement is reconciled with what the lease's finalized statements froze in every accounting scope (issue #805): adds the function `lease_frozen_advance_credits(org, leases, advance_type, from_day, to_day)`. Since #805 a statement credits the advances of its lease whichever scope's account received them, so the statements of two scopes share each advance; row security shows a session the finalized statements of the selected scope only, so a refund after the other scope finalized, a lease end shortened after it and two statements of identical bounds in two scopes (0182 allows them) credited the same advance twice. For each of the given leases that the statement is admitted for, the function returns one row per active (not superseded) finalized tenant statement of the organization whose period shares a calendar year with `from_day` to `to_day` and whose advance of `advance_type` (`NK_VORAUSZAHLUNG` or `HK_VORAUSZAHLUNG`) was derived: its period and the credit it froze per assigned year and month (year, month, amount, combined and unallocated amount), and for a snapshot that recorded no breakdown the lease end and the total it froze. It returns no statement id, scope, result, cost position, tenant or text, so a caller without a grant for the other scope learns the credit figures it has to reconcile with and nothing else. It answers only where the statement itself is admitted: for the caller's organization and, per lease, where `payment_computation_context_valid` (0036) accepts the lease, so an unknown id, a lease of another organization, a lease outside the selected scope and a caller without a grant get no rows. The function has definer rights, `search_path=pg_catalog,pg_temp`, row security off, `EXECUTE` revoked from PUBLIC and granted to `app_rw`. No row is read or rewritten by the migration and no data can be lost: downgrade drops the function and needs no data check; a statement then reconciles with the statements of its own scope only again. Existing statements, credits and snapshots are unchanged. The 0215 runtime does not call the function; 0215 stays as an accepted source. |
| 0217 (accepted source; parent 0216) | The count of earlier demands of a lease does not depend on whether the inputs of its property are classified (issue #755). `lease_item_demand_count(org, lease, item_vars)` (0203) returned 0 whenever `payment_computation_context_valid` (0036) refused the lease, and that function refuses as soon as one bank account, payment, cost entry, settlement run or plan of the lease's property has no accounting scope. Creating a draft refuses that state before it counts, but issuing a draft does not, and since the issue of a draft counts again the 0 was read as "nobody demanded these items before": a stale draft of a tenant's accounting scope was issued at level 1 without its fee, and a correct level-2 draft was refused with a wrong sentence. The revision replaces the function (`CREATE OR REPLACE`) and removes that one condition: the number now reads the issued, not cancelled notices of the lease in every accounting scope and nothing else. What stays: the argument organization must be the organization of the session (otherwise 0, so organization B gets 0 for organization A's lease ids), an `item_vars` that is no array gets 0, the match of an item, each notice counted once, and one integer as the only answer. What goes with the condition is the second admission of 0203 (the caller's live `read` grant for the selected scope, a lease the selected scope covers, an unscoped session only for a property without scopes) and the two advisory locks the context function took: the two callers that pass a lease and a scope, creating a draft and issuing one, enter the scope and hold the organization's `financial-inputs` lock themselves. Signature, language, `VOLATILE`, definer rights, `search_path=pg_catalog,pg_temp`, `row_security=off`, owner and grants (`EXECUTE` revoked from PUBLIC, granted to `app_rw`) are those of 0203. No row is read or rewritten by the migration and no data can be lost: `downgrade()` replaces the function with the body of 0203 again, and the count of a state with an unclassified input is then 0 once more. 0216 stays as an accepted source. |
| 0218 (accepted source; parent 0217) | The owners of a unit on the day of the resolution receive its Abrechnungsspitze, frozen beside the link of 0214 (issue #901). From the link on, the Spitze of each unit of a finalized WEG annual statement belongs to the owners of the unit on the day of the resolution instead of the owners of the statement's key date; they are frozen in the same transaction as the link in the new organization-scoped table `settlement_run_recipient`: one row per statement, unit and owner with the owner's name on that day and the owner's cent-exact share (`amount`) of the unit's Spitze. Composite foreign keys point to the link of 0214 (which gains `UNIQUE(organization_id, settlement_run_id)` for it), `unit` and `owner_profile`. The guard `guard_settlement_run_recipient()` (definer, EXECUTE revoked from PUBLIC) accepts only an INSERT of the signed-in organization that names a unit of the linked, finalized `WEG_JAHRESABRECHNUNG` (a unit of its frozen `result.units`) and an owner who owns that unit on the day of the resolution (an uncorrected `ownership_history` row, `valid_to` exclusive), and refuses every UPDATE and DELETE with the same error. The deferred constraint trigger `settlement_run_recipients_complete` (on the recipients and on the link, `check_settlement_run_recipients()`, definer, EXECUTE revoked from PUBLIC) fails the transaction unless every unit of a linked statement with a Spitze per unit has recipients whose shares add up to the unit's frozen Abrechnungsspitze, so a link of such a statement cannot be committed without its recipients, and unless every recipient was written by the same transaction as its link (the same `xmin`), so the recipients are closed once the link exists and a later transaction adds none; a statement of an engine before `m4.14.0` has no `result.units` and freezes none. Row-level security: recipients are visible with their statement, and writing one needs the roles and the `approve` capability of the statement's scope that the link needs, and the link. The retention catalog of 0147 classifies the table as `retain` (the guard refuses DELETE; no existing table gains a trigger), and the recipients are bound like the addressees of a dated document (0162): `person_retention_categories()` gains a second `FINALIZED_OWNERSHIP` row for `settlement_run` whose recipient join is the new table with the statement's source deadline (the previous body is kept privately as `person_retention_categories_before0215()`, EXECUTE revoked from every runtime role), and `organization_retention_plan()` gains an edge that carries each recipient's owner profile with the statement's deadline. The table holds a text column (the frozen name). No existing row changes and links written by 0214 get no recipients. `downgrade()` refuses while a recipient exists and otherwise drops the table, its two functions, the trigger on the link and the unique constraint of the link, and restores both retention function bodies. The 0214 runtime does not read the table; 0214 stays as an accepted source. |
| 0219 (accepted source; parent 0218) | A special levy is not allocated to an ownership row that was corrected before it (issue #765). An ownership row that is corrected (0190) stays in the history beside its replacement and every calculation reads the uncorrected rows; the levy service allocates from the uncorrected rows of the due date only, and a moved allocation (0191) must name an uncorrected row, but the deferred check `validate_special_levy_total()` accepted a counting allocation on a corrected row in the transaction that creates the levy, so only the service stopped one. The check now accepts a corrected row only when its correction came at or after the creation of the levy (`ownership_history.corrected_at >= special_levy.created_at`), which is the row a restored levy was calculated from; a counting row on a row that was already corrected when the levy was created is refused at commit with SQLSTATE `23514` (`Allocation does not match due-date ownership`). The function is replaced with `CREATE OR REPLACE` from its stored definition, one expression changed (the upgrade and the downgrade abort when the stored text is not the one of 0191); owner, definer rights, `search_path` and `row_security = off` stay. The rule applies to the rows a transaction writes from now on, so no existing row is read, rewritten or re-checked and the upgrade needs no preflight; an archive of an earlier state restores as before, because it carries the time of the levy and of the correction. No table, column, index, trigger or policy is created, dropped or changed, so no DELETE trigger changes and the retention catalog of 0147 sees the same tables. `downgrade()` restores the expression of 0191 and refuses nothing. The 0218 runtime does not depend on the new rule: its service already allocates from uncorrected rows only; 0218 stays as an accepted source. |
| 0220 (accepted source; parent 0219) | A scope binding cannot give overlapping statements of one lease to two accounting scopes (issue #546). 0182 refuses a new or moved lease statement that overlaps an active statement of another scope, but an administrator could still classify two existing, unclassified statements of one lease into two different scopes afterwards (`POST /api/accounting-scopes/{scope_id}/bindings` with `resource_type` `settlement_run`), because the binding table had no period check. The trigger `guard_binding_settlement_period_overlap` on `accounting_scope_binding` (after each insert of a binding of a settlement run; `SECURITY DEFINER`, row security off, EXECUTE revoked from PUBLIC) refuses a binding when another active (non-superseded) statement of the same lease and run type overlaps the bound statement's period without identical bounds and is bound to a different scope: SQLSTATE `23P01`, constraint `settlement_run_active_period`, no row data; the binding endpoint answers 409 `settlement_period_conflict` with the German message of 0182. It takes the advisory lock of 0182 for the lease and run type, so concurrent classifications and creations serialize. A statement without a binding does not count, so unclassified statements can still be classified one after the other and an archive restore stays independent of row order (the import inserts every statement before its bindings); a new statement is bound before its row exists and stays with 0182; superseded statements, identical bounds, statements without a lease (WEG annual statements) and other leases or run types are not compared. An archive that already holds overlapping statements of one lease in two scopes is therefore refused at its second binding (`IMPORT_INTEGRITY_REFUSAL`). Existing rows are neither read nor rewritten, so an overlap that already exists stays readable and usable; no column, index or table changes and no DELETE trigger is added, so the retention catalog of 0147 sees the same tables. It locks `accounting_scope_binding` first like the revisions that change a table (contention aborts the upgrade). `downgrade()` drops the trigger and the function and needs no data check. The 0219 runtime does not depend on the guard; 0219 stays as an accepted source. |
| 0221 (accepted source; parent 0220) | A receipt version can move past a confirmed correction (issue #947). `guard_invoice_custody()` (0082, re-read by 0109) let a new version of a receipt change its cost item only to the direct correction of the previous version's cost item. A correction of a confirmed cost item needs no receipt to be confirmed, so it can be confirmed while the receipt still hangs on the original and be corrected again; the open end of that chain was then two or more steps away, and every attempt failed with `Invoice successor must retain cost or its correction`, so the receipt could not be attached to any cost item. The revision replaces the function in place (`CREATE OR REPLACE`: owner, definer rights, `search_path`, `row_security = off` and the ACL that 0211 closed stay) and widens that one condition: the cost item of the new version must be the previous version's cost item or a later item of the chain that starts at it (`superseded_by_id` followed inside the organization, a cycle ends the walk). An unrelated item, an earlier item of the chain and another organization's item are refused as before; the status of an item is not looked at, as before. No table is read or changed and nothing can be lost; the trigger checks a successor only when it is inserted, so `downgrade()` restores the previous body and leaves every stored version where it is. The 0220 runtime keeps working on 0221 (it only ever asked for the direct correction); 0220 stays as an accepted source. |
| 0222 (accepted source; parent 0221) | A split payer's manual reserve contribution is capped by what the ledger correction leaves (issue #463). `reserve_contribution_headroom` (0149) bounds the manual `CONTRIBUTION` entries of a unit in the service and in the definer ledger guard. It measured only the reserve share of the unit's Hausgeld against what was credited to the unit, so for a payer whose separate `RUECKLAGENANTEIL` covers her Hausgeld-Soll (#447) a payment assigned by hand below its plan share, even to zero, still left room for a manual entry that counted the same euros twice. The revision replaces the two aggregates of the stored function text (the technique of 0190) and limits the reserve share per payer and unit to the credited share plus the room that the planned reserve leaves after the covered reserve payment, `max(0, planned reserve - R_c - credited shares)`, distributed to her units by the plan cells. A payer without plan Soll, without reserve cash or with `R_c = 0`, and a run without a plan of exactly its period, keep the previous headroom. No table, column, index, trigger, privilege or row changes, so no retained data is rewritten, no DELETE trigger changes and the retention catalog of 0147 sees the same tables; the function keeps its owner, privileges, signature and volatility. A draft correction entered before the revision that exceeds the new headroom is reported as unsupported (computation and finalization of that draft refuse until it is reduced or deleted); finalized periods keep their frozen figures. `downgrade()` restores the body of 0149 as patched by 0190 and refuses to run when the stored text is not the one this chain produced; the function holds no data. The 0221 runtime keeps working on a 0222 database (the guard only refuses more); 0221 stays an accepted source. |
| 0223 (accepted source; parent 0222) | The reserve history guard checks the standing statement of each period (issue #1067). `reserve_history_access` (0149) refuses a reserve computation with 42501 (answered as `RESERVE_NOT_FOUND`) when the caller cannot read one of the finalized statements the history is made of, so that a period the caller may not see never becomes an opening balance of zero. It listed them by `superseded_by_id IS NULL`, which a correction sets on the statement it corrects when it is created as a draft, so a statement whose correction was only a draft dropped out of the check. The revision replaces that one condition by `NOT EXISTS (SELECT 1 FROM public.settlement_run s WHERE s.organization_id=r.organization_id AND s.id=r.superseded_by_id AND s.status='finalized')`: a finalized statement stands unless a finalized run follows it, which is the rule the reserve ledger, the previous-statement read and the WEG period check apply (`app/repositories/weg_statement_chain.py`). The revision patches the stored function text in place (the technique of 0190 and 0222; `CREATE OR REPLACE` keeps owner, privileges, signature, volatility, `SECURITY DEFINER`, `search_path` and `row_security = off`). No table, column, index, trigger, privilege or row changes, so no retained data is rewritten, no DELETE trigger changes and the retention catalog of 0147 sees the same tables. `downgrade()` restores the body of 0149 verbatim and refuses to run when the stored text is not the one this revision wrote; the function holds no data. The 0222 runtime keeps working on a 0223 database (the guard only refuses more); 0222 stays an accepted source. |
| 0224 (accepted source; parent 0223) | A tenant statement draft can be deleted with its working data (issue #556, owner decision of 2026-11-30). A draft whose data basis was confirmed, that was calculated or that sits in an Abrechnungskreis could not be deleted, because the rows that hang on it are append-only: the confirmation of the data basis (`coverage_declaration`), the receipts of its calculations and their attestations (`financial_computation_receipt`, `financial_computation_attestation`) and the assignment to an Abrechnungskreis (`accounting_scope_binding`). The revision patches two stored function texts in place (the technique of 0152 and 0223; `CREATE OR REPLACE` keeps owner, privileges, signature and `search_path`) and adds three functions, no table, column, index, trigger or privilege. `guard_weg_draft_delete()` (0151), the row trigger of every `settlement_run` DELETE, gets a branch for `BK_MIETER`: it asks the new `tenant_draft_delete_reason()` and refuses with SQLSTATE 23514 (constraint `settlement_delete_correction`, `settlement_delete_has_payment` or `settlement_delete_allocation_correction`) a draft that is the draft of a correction run, that a payment names or that an allocation correction names as affected, and, in a strict organization, one whose confirmation or result the caller lacks the complete financial source authority to delete (`settlement_delete_source_access_required`); otherwise it deletes the draft's receipts, attestations, confirmations and assignment itself, children before parents, and the run follows (the application deletes the computed lines first; the foreign key refuses a run that still has some). A finalized run is left to `trg_settlement_run_immutability`, which refuses it as before. `protect_scope_evidence()` (0032, 0147) lets a DELETE of a binding, a receipt or an attestation pass only nested in that branch (trigger depth above one, the run named by the transaction-local marker `app.discarding_settlement_run`, the run still a deletable tenant draft); every other DELETE and every UPDATE is refused as before, and the runtime role still has no DELETE privilege on these tables. No DELETE trigger is added, so the retention catalog of 0147 sees the same tables and dispositions. Existing rows are not rewritten. `downgrade()` restores both bodies verbatim (it replaces the text this revision wrote) and drops the three functions; it holds no data. The 0223 runtime keeps working on a 0224 database (a draft it could not delete is simply deletable by an application that asks); 0223 stays an accepted source. |
| 0225 (accepted source; parent 0224) | The correction draft of a WEG statement can be deleted with its working data, and the statement it corrects stands again (issue #1116, owner decision of 2026-11-30 on #556, which applies to a WEG correction draft unchanged). A correction of a finalized Jahresabrechnung or Vermögensbericht is a draft that the finalized statement names in `superseded_by_id`; `weg_draft_delete_reason()` (0151) refused every such draft (`SETTLEMENT_DELETE_NOT_DRAFT`), so a correction begun by mistake kept the year for good. The revision patches three stored function texts in place (the technique of 0152, 0223 and 0224; `CREATE OR REPLACE` keeps owner, privileges, signature and `search_path`), no table, column, index, trigger or privilege is added. `weg_draft_delete_reason(public.settlement_run)` no longer calls a draft `SETTLEMENT_DELETE_NOT_DRAFT` that a finalized statement of its own kind names as its successor; for it the booked cash of its period (which belongs to the statement it corrects), its assignment to an Abrechnungskreis, its confirmation of the data basis and its receipts are no reason, while a payment that names the draft (`settlement_delete_has_bookings`), an entry of its own in the reserve ledger (`settlement_delete_has_ledger`) and an allocation correction that names it as affected (`settlement_delete_has_evidence`) still refuse, as does a draft that anything else names as successor and every ordinary draft, judged as before. `guard_weg_draft_delete()` (0151, 0224), the row trigger of every `settlement_run` DELETE, removes such a draft's receipts, attestations, confirmation and assignment itself, children before parents (the application deletes the computed lines first), and clears `superseded_by_id` of the statement it corrects, which is the one column that `trg_settlement_run_immutability` lets change on a finalized run; it must do so there because the rule needs that pointer to know the draft is a correction. `tenant_draft_discarding(text,jsonb)` (0224), which `protect_scope_evidence()` asks, lets the DELETE of a binding, a receipt or an attestation pass for a WEG draft as for a tenant draft: nested in that trigger, for the run named by the transaction-local marker `app.discarding_settlement_run`, while the rule says the run is deletable; `protect_scope_evidence()` itself does not change, and every other DELETE and every UPDATE of these rows is refused as before. The payload, digest, lines and PDF of the finalized statement are not touched. No DELETE trigger is added, so the retention catalog of 0147 reads `weg_draft_delete_reason()` as before and classifies a correction draft as deletable (the retained statement that names it keeps it as its required ancestor in an organization erasure). The revision locks the four tables like 0224 (contention aborts the upgrade). `downgrade()` restores the previous bodies verbatim and refuses to run, before it writes anything, when a stored text is not the one this revision wrote; it holds no data. The 0224 runtime keeps working on a 0225 database (a correction draft it could not delete is simply deletable by an application that asks); 0224 stays an accepted source. |
| 0226 (accepted source; parent 0225) | An owner payment names the unit it pays (issue #1124, part A of #1051; owner decision of 2026-12-01: the co-owners of a unit are one party with one claim and one account per unit, and the payer decides with the purpose of the transfer which unit a payment is for). Adds `payment.unit_id` (nullable `uuid`) with the composite key `fk_payment_unit_property_tenant`, `(organization_id, property_id, unit_id)` to `unit(organization_id, property_id, id)` `ON DELETE RESTRICT` (MATCH SIMPLE: a payment without a unit is not checked), and replaces the body of `trg_payment_immutability()` (0210): `unit_id` is frozen once a payment is booked (SQLSTATE P0001, `GoBD: Cannot change unit_id on booked payment`) and the Storno rule of 0208 compares it, so a booked Storno names the unit of its original (a unit against NULL is a difference); `REVERSAL_COPIED_COLUMNS` carries it. No existing row is rewritten or backfilled: every booked payment keeps `unit_id` NULL ("no unit stated", never read as a unit or as zero), because a booked row is frozen and a unit derived from ownership would be a guess recorded as a fact. No trigger, DELETE trigger or index is added, so the retention catalog of 0147 sees the same table; the retention plan follows foreign keys, so the unit that a retained booked payment names is retained with it as a required dependency. The function keeps owner, definer rights, `search_path`, `row_security = off` and its ACL (`CREATE OR REPLACE`). The revision locks `payment` (`ACCESS EXCLUSIVE ... NOWAIT`; contention aborts the upgrade). `downgrade()` refuses, naming only the number of rows, while a payment names a unit (the older schema cannot hold it); otherwise it restores the function of 0210 verbatim and drops the key and the column. The 0225 runtime keeps working on a 0226 database as long as no payment names a unit (it never writes one, and its Storno of a payment that names one would be refused by the database); 0225 stays an accepted source. |
| 0227 (accepted source; parent 0226) | A draft takes back its own withdrawal and adjustment corrections in the reserve ledger, also the correction draft of a finalized WEG statement (issue #1143, owner decision of 2026-12-07 on #1137: a correction draft can take back its own entries while it is a draft; reserve-ledger entries are never deleted, so a take-back is a counter-entry). `guard_reserve_ledger()` (0149, 0154, 0161) accepted a counter-entry only for a unit contribution and refused every counter-entry in a period with a finalized statement, which is always true for a correction draft (the statement it corrects). The revision patches the stored function text in place (the technique of 0154 and 0225; `CREATE OR REPLACE` keeps owner, privileges, signature, `SECURITY DEFINER`, `search_path` and `row_security = off`); no table, column, index, trigger, policy or privilege is added, the append-only branch stays, so the retention catalog of 0147 sees the same table. A counter-entry is accepted when one predicate holds, the same as the service's `ReserveLedgerRepository.takeable_entries`: the run of the original entry is a draft and no finalized statement of the same period lists the entry in its frozen `reserve_ledger.entries` (violation: constraint `reserve_correction_inherited`, answered 409 `RESERVE_PERIOD_FINALIZED`). For a withdrawal or an adjustment the counter-entry is exactly one of the same component, the negated remainder, with the same Kostenbeleg and Beschluss (the evidence the original passed; the check that the cost entry is still confirmed and current and the Beschluss accepted is skipped for such a row); a counter-entry of an entry that is already taken back is refused (`reserve_correction_already_zero`). The funding of the cost chain stays inside its limits through `reserve_funded_amount`: it does not fall below 0,00 EUR (`reserve_adjustment_exceeds_withdrawals`) and does not rise above the gross amount the entry was checked against, the larger of the gross amount of the Kostenbeleg item the entry names and of the chain's countable cost entry, its last confirmed item (`reserve_payout_evidence_required`; a take-back that lowers the funding is bound by 0,00 EUR only). The action list of `erase_person_reserve_reasons()` and of the exception in `guard_audit_event_payload()` (both 0161) gains `reserve.override_reversed`, the audit event of a take-back, so that a person's name in its reason copy is scrubbed like that of `reserve.override_added`. The revision locks `reserve_ledger_entry` and `settlement_run` (`SHARE ROW EXCLUSIVE ... NOWAIT`; contention aborts the upgrade) and refuses before anything is written when a function does not hold the text it replaces. `downgrade()` refuses, naming only the number of rows, while a counter-entry exists that the older guard refuses (one of a withdrawal or adjustment, or one written after a finalized statement of its period was finalized); otherwise it puts the three function texts back. No frozen payload, digest or PDF changes, `ENGINE_VERSION` stays. The 0226 runtime keeps working on a 0227 database; 0226 stays an accepted source. |
| 0228 (accepted source; parent 0227) | A dunning draft without an Abrechnungskreis stores the period it was made for (issue #1070, owner decision of 2026-12-03 on the follow-up of #973; the owner draft of #1065 moved into the same place by the amendment of 2026-12-08). The issue of a draft reads the lease account again over the period the draft was made for; a draft in an Abrechnungskreis keeps that period in `dunning_scope_context`, a tenant draft without one kept none and was read over whole calendar years, which refused a part month although nothing moved, and an owner draft without one kept it as the internal key `_dunning_period` in its first frozen item (the code of 0227, not released). The revision adds `dunning_notice.period_start` and `period_end` (nullable `date`, so every existing row is valid with both null) with the CHECK `ck_dunning_notice_period` (both or neither, start not after end) and patches the stored text of `trg_dunning_notice_immutability()` in place (the technique of 0129; `CREATE OR REPLACE` keeps owner, privileges and attributes, and the revision refuses a function text that does not hold the one place it extends) so that an issued notice refuses a change of either column like every other frozen column. No table, no DELETE trigger, policy or privilege is added, so the retention catalog of 0147 sees the same tables and the row policies of `dunning_notice` cover the new columns; the organization export and import carry the columns like the others. `upgrade()` moves the key `_dunning_period` of every open draft into the columns and removes it from the first item (a key that cannot be a period is removed without a move); issued notices and cancelled drafts are not touched, their frozen items keep the key and nothing reads it. No row is backfilled otherwise: the period of a draft made before cannot be derived from its stored rows, so such a tenant draft is read over whole calendar years as before and keeps the whole-months hint. `downgrade()` writes the period of every open owner draft back as the key of its first item, which the 0227 code reads, and drops the columns; it refuses while any other notice holds a period (an issued notice, a cancelled draft, a tenant draft), because each would lose it, naming no row but the number of each kind (`Cannot downgrade 0228: stored periods would be lost (issued notices: N, tenant drafts: M, other: K); ...`, a cancelled draft counting as other) and the way out: an issued notice can be neither changed nor removed, so the way below 0228 is a restore of a backup taken before it, while tenant drafts alone can be deleted instead (issue #1185, owner decision of 2026-12-08: the text of the refusal changed inside 0228 while it is unreleased). The 0227 runtime keeps working on a 0228 database (it reads an owner draft without the key over the years of its items and refuses an item without a year); 0227 stays an accepted source. |
| 0229 (accepted source; parent 0228) | Reminder fees of owner notices are held per WEG property and level, with the date of the owners' resolution (issue #1054, owner decision of 2026-12-01 on #785, question 8, a product rule subject to confirmation by a specialist; the free override fee of an owner notice stays, owner decision of 2026-12-01 on #1054). Until now an owner notice took the fee of the organization's dunning settings, although nothing says on what basis an owner owes a fee; the settings stay what they are for tenants. The revision adds the table `weg_dunning_fee`: `organization_id`, `property_id`, `level` (`smallint`, 1 to 3), `amount` (`numeric(14,2)`, not negative, not NaN) and `resolved_on` (`date`), one row per property and level (`UNIQUE(organization_id, property_id, level)`), with a composite foreign key to `property(organization_id, id)`. Row-level security is enabled and forced with the policies of `dunning_settings`: a row is read by every member of the organization and written by its administrator only (the API resolves the property and checks its master-data right first; no policy calls `property_master_access`, so a reader never reads an unknown fee as 0,00 EUR); `app_rw` holds SELECT, INSERT, UPDATE and DELETE like on `dunning_settings` (the retention catalog of 0147 classifies a table without a runtime DELETE as retained, and the organization's erasure removes these rows), `app_review` holds nothing, and `app_worker` reaches the table only through its membership of `app_rw`, as on every table. The only trigger is the lifecycle guard every organization table carries and the catalog exempts, so no existing table changes its disposition and the retention catalog is not touched. No row is created: no property holds a fee, so from the release on an owner notice carries no fee until one is held. No column of `dunning_notice` changes: the date of the resolution of a new notice is stored in its first frozen item (the internal key `_dunning_fee_resolved_on`), which the immutability trigger already freezes. Issued notices and drafts made before keep their stored amounts. `downgrade()` refuses, naming no row, while any fee is held (the 0228 runtime cannot represent it) and otherwise drops the table. The 0228 runtime keeps working on a 0229 database: it charges owners the fee of the settings as before and shows the internal key of a notice made after this revision among that notice's items; 0228 stays an accepted source. |
| 0230 (accepted source; parent 0229) | An owner notice is made for a unit and concerns all its owners (issue #1127, part D of #1051; owner decisions of 2026-12-01 and 2026-12-03: the co-owners of a unit are one party with one claim, and there is no notice per co-owner). Adds `dunning_notice.unit_id` (nullable `uuid`) with the composite foreign key `fk_dunning_notice_unit (organization_id, unit_id)` to `unit(organization_id, id)` and the index `ix_dunning_notice_unit`; the counterparty check `ck_dunning_notice_one_counterparty` becomes `num_nonnulls(tenant_profile_id, owner_profile_id, unit_id) = 1`, and the new check `ck_dunning_notice_unit_owners` requires an issued unit notice to hold a non-empty list of uuid strings at `frozen_display_names->'values'->'owner_profile_ids'`. New functions: `dunning_notice_owner_ids(org, unit, status, frozen, items)` (the one answer to which owners a unit notice concerns: the frozen ids once issued, else the owners of the unit on the due day of every item; NULL where that is unknown), `dunning_legacy_subject_clear(org, tenant, owner, unit)` (a unit notice is legacy-clear only when its unit's property has no classified finance), a six-argument `dunning_scope_access`, `dunning_unit_history_complete`, `dunning_notice_contact_access` and `dunning_notice_contact_access_at_mode` (a user needs the owner rule for every owner the notice concerns, never for one of them). The policies `dunning_contact_read/insert/update/delete` and `dunning_bound_read` are replaced to call them. `validate_dunning_context()` (copied to `validate_dunning_context_before0230`) accepts the plan line and the levy allocations of the unit inside the scope, `authorize_dunning_write()` locks `unit_id` with the counterparty and passes the unit to the legacy checks, `trg_dunning_notice_immutability()` freezes `unit_id`, the two person-erasure completeness checks (`privacy_context_before_source`, `privacy_source_context_complete`) count an issued unit notice for each frozen owner, `person_retention_categories()` (copied to `person_retention_categories_before0230`) binds an issued unit notice to its frozen owners, and `organization_retention_plan()` retains their owner profiles with the notice's deadline. `access_coverage_actor_access` projects a unit notice through `dunning_notice_contact_access_at_mode`. No existing row is updated; no table and no DELETE trigger is added, so the retention catalog of 0147 is unchanged. Drafts made before and issued owner notices keep their one owner; an owner draft is refused at issue and discarded. `downgrade()` refuses, naming no row, while any notice names a unit (the 0229 runtime cannot read it and the column would be lost) and otherwise restores every function body, the policies and the check of 0229 and drops the column; 0229 stays an accepted source. |
| 0231 (accepted source; parent 0230) | The database refuses an issued unit notice frozen to the wrong owners (issue #1210, follow-up of #1127). Access, erasure, retention and the mailing of an issued unit notice follow the owner ids frozen into `frozen_display_names->'values'->'owner_profile_ids'`, and `ck_dunning_notice_unit_owners` (0230) checks only their shape, so the every-owner rule rested on the service alone. The revision adds the function `trg_dunning_unit_frozen_owners()` (SECURITY INVOKER, `search_path` pinned; it reads no table itself) and the trigger `dunning_unit_frozen_owners` (`AFTER INSERT OR UPDATE ON dunning_notice FOR EACH ROW WHEN (NEW.unit_id IS NOT NULL AND NEW.status = 'issued')`). At the issue, the UPDATE that turns a draft into an issued notice, the frozen list must be exactly the answer of `dunning_notice_owner_ids(org, unit, 'draft', NULL, items)` (0230, SECURITY DEFINER, row security off, filtered by the organization): the owners of the unit on the due day of every item (due date, else the first of the item's month; uncorrected ownership rows, `valid_from` inclusive, `valid_to` exclusive; the owners of all days together), each once, in any order. One of two owners, an extra or unknown id, an owner of another unit or of another organization, an owner named twice, a day without an owner and a list of no items are refused with SQLSTATE 23514 and the constraint name `dunning_unit_frozen_owners`. A row inserted already issued is a restored original (the organization import; the service never inserts one): a correction of the ownership history made after the issue would make a correct original look wrong, so it is not compared with the owners of today and is refused only when it names an owner twice. Drafts, tenant notices, owner notices of one owner and an issued notice (the immutability trigger's) are not touched; a session without `app.current_org_id` is outside the rule, as it is outside `authorize_dunning_write()`. No existing row is examined or changed: the owners of an old issue cannot be derived from today's ownership history, an issued notice is GoBD-immutable and a refusal of the upgrade would have no way out; the rule starts with the next issue. No table, column, policy or privilege is added and the trigger has no DELETE event, so the retention catalog of 0147 is unchanged. `downgrade()` drops the trigger and the function and loses no data. |
| 0232 (accepted source; parent 0231) | The SQL that decides a retention end takes the year and the day in German time (issue #1209, owner decision of 2026-12-01 on #749: German time decides every booking year and every end of a retention period). Three functions read the database session's day, which is UTC on the server, and are replaced with `CREATE OR REPLACE FUNCTION` on their present text (owner, `SECURITY DEFINER`, pinned `search_path`, `row_security`, volatility and grants unchanged; each replaced piece must occur exactly as often as expected or the revision stops): `retention_base_until(jsonb)` (0160, the one place that turns the dates of a retained row into its end) takes the year of `created_at` and `registered_at` as `(<value>::timestamptz AT TIME ZONE 'Europe/Berlin')::date`, and a row without any date takes `(now() AT TIME ZONE 'Europe/Berlin')::date` instead of `CURRENT_DATE`; `organization_deletion_preview(uuid)` (0147, patched by 0148) counts the persons with `retention_until >=` the German day; `apply_person_privacy(uuid,uuid,text)` (0069, patched by 0161) compares a lease or ownership end (`valid_to >`) and a retention end (`until_date >=`) with the German day. `organization_retention_plan` holds no day of its own since 0160 and is not replaced; it, the status of a person and the erasure run read the corrected ends through `retention_source_until`. A retained row stamped in the first hour of 01.01. (still 31.12. in UTC) now ends one year later: stamped 2026-12-31 23:30 UTC (01.01.2027 00:30 in Berlin) it is kept to 2035-12-31, not 2034-12-31. No stored retention date and no row is rewritten, so an end that an earlier plan, preview or erasure used is not revisited; no table, trigger or policy is added and no DELETE trigger changes, so the retention catalog of 0147 is unchanged. `downgrade()` replaces the same pieces back and restores the three function texts of 0231; it loses no data. |
| 0233 (accepted source; parent 0232) | The retention plan finds the retained entry of a child row by equality instead of JSON containment (issue #296). `organization_retention_plan(uuid)` (0147) keeps the ancestors of every retained row in a loop over the foreign keys; each statement of the loop joined the child rows of the organization to the retained entries of the child table with `to_jsonb(c) @> w.identity`, which no index answers, so its time grew with the square of the retained rows, and the erasure preview `organization_deletion_preview(uuid)` and the operator erasure, which read the plan, with it. Measured on the test database with a synthetic WEG organization of 17 units (1024 settlement lines, 840 booked payments): the plan did not finish within 30 s, one statement of the loop alone took 11.7 s; with the revision the whole plan takes about 4 s. The function is replaced with `CREATE OR REPLACE FUNCTION` on its present text (owner, `SECURITY DEFINER`, pinned `search_path`, `row_security`, volatility and grants unchanged; each of the four replaced pieces must occur exactly once or the revision stops): the loop builds the `jsonb_build_object` of the child table's primary key, as it does for the parent, and joins `w.identity=` that object, which the work table's primary key `(entity, identity)` answers. Every identity the plan writes for a table is the object of that table's primary key and no primary-key column is an array, composite, range or JSON, so the plan lists the same entities, identities, retention ends and legal bases as before (compared row by row with the text of 0232 by `backend/tests/test_retention_plan_cost.py`). No row is rewritten; no table, trigger, policy or privilege is added and no DELETE trigger changes, so the retention catalog of 0147 is unchanged. `downgrade()` replaces the four pieces back and restores the text of 0232; it loses no data. |
| 0234 (accepted source; parent 0233) | The organization import restores property creation receipts and CSV master-data import batches with their archived actor (issue #750, owner decision of 2026-12-01; ADR 0016). `master_delete_reference_kind` (0137) refuses to delete a property, unit or person that a `property_creation_receipt` or a `master_import_batch` names, and the import left both tables out, so the restored records could be deleted. The insert policies `property_creation_insert` (0061) and `master_import_insert` (0134) bind `actor_user_id` to the signed-in user; the revision gives that condition of each policy exactly one alternative, the new function `import_restores_receipt(text,uuid,uuid,uuid)` (plpgsql, `STABLE`, `SECURITY DEFINER`, `search_path` pinned, executable by `app_rw` only). It is true only while the transaction-local setting of the table (`app.organization_import_property_creation_receipt` or `app.organization_import_master_import_batch`, JSON `actor_user_id` and `request_key`, which only the import sets) names exactly this row, the actor is an inactive account of the same organization with the unusable password `!` (an import placeholder) and the signed-in user is an active administrator of it; a missing, empty or malformed setting answers false and never raises. Every other condition of both policies stays (organization, role administrator or clerk, for a receipt the `prepare` right on its property). The read policies `property_creation_read` (0061) and `master_import_read` (0134) show a row to its own actor only, so the export of an administrator missed the receipts of every other member; the revision gives that condition of each read policy exactly one alternative as well, the new function `organization_export_reads(uuid)` (`STABLE`, runs with the caller's rights, `search_path` pinned, executable by `app_rw` only). It is true only while the transaction-local setting `app.organization_export`, which only the organization export sets around its one snapshot statement, equals this organization's id and the signed-in user is an active administrator of it; a clerk, a reader, a deactivated administrator, a session of another organization and an administrator outside the export read what they read before. The immutability triggers and the table grants are unchanged. No table, column, trigger or DELETE trigger is added, so the retention catalog of 0147 is unchanged, and no row is read or rewritten. `downgrade()` restores the four policies of 0061 and 0134 and drops both functions; restored receipts stay valid rows, so it needs no data check and loses no data. The 0233 runtime keeps working on a 0234 database: it skips both tables on import as before. |
| 0235 (accepted source; parent 0234) | The retention ends of a WEG annual statement's link to its resolution and of the computation receipts of statements and plans follow their own dates (issue #1038). `retention_base_until(jsonb)` (0160, patched by 0232) turns the dates of a retained row into its retention end: a stored `retention_until`, else the end of the eighth year after the year of the first of `period_end`, the later of `invoice_date` and `service_period_to`, `issue_date`, `value_date`, `created_at` and `registered_at`, else of today in German time; `retention_source_until(text,jsonb)` (0160, patched by 0162) starts from it for every retained row of `organization_retention_plan`. The link `settlement_run_resolution` (0214) has only `resolution_date`, the owners of the day of the resolution frozen with it, `settlement_run_recipient` (0218), have no date at all, and `financial_computation_receipt` (0115), written by every computation and finalization through the app, has only `recorded_at`, so the plan gave all three the end of the year of the day it ran plus eight years, and its dependency loop raised the statement, the resolution and the meeting to that moving end. The revision patches both functions in their present text (`CREATE OR REPLACE` on `pg_get_functiondef`, each piece exactly once and not yet applied; owner, `SECURITY DEFINER`, volatility, pinned settings and grants unchanged): `retention_base_until` reads `recorded_at` (German time) and then `resolution_date` after `registered_at` and before today; `retention_source_until` keeps the link and each recipient to the later of the end of the resolution and the end of their statement (its `period_end`; one lookup of link and statement by primary key), and a receipt to the later of the end of its recording and the end of the statement or plan it computed (one lookup by primary key). A statement 2026 linked to a resolution of 20.04.2027 keeps link and recipients to 31.12.2035, one linked to a resolution of 20.11.2025 to 31.12.2034; a receipt written in 2026 for a plan of 2030 is kept to 31.12.2038; the statement, the resolution and the meeting at least as long. No other row's end changes: `financial_computation_receipt` is the only table with a `recorded_at`, `resolution_register_entry` (0167), the only other table with a `resolution_date`, has a `created_at`, which is found first, and a missing or empty `recorded_at` or `resolution_date` falls back to today as before. `organization_retention_plan` is unchanged, so the deletion preview and the operator erasure read the new ends at about the cost they had. No row is read or rewritten and no table, trigger, policy or DELETE trigger is added, so the retention catalog of 0147 is unchanged. `downgrade()` replaces both pieces back and restores the texts of 0234; no data is involved. The 0234 runtime keeps working on a 0235 database: it calls the same functions. |
| 0236 (accepted source; parent 0235) | Saved Mahneinstellungen and AI settings no longer make an organization non-empty for archive import (issue #416). `organization_import_admission(uuid,jsonb)` (0147, patched by 0184, 0185, 0186, 0188 and 0215) counts every public table with an `organization_id` outside its exclusion list, and `dunning_settings` (0174) and `organization_ai_settings` (0178) were counted, so one saved row refused every import with 409. The revision appends both names to the exclusion list; the end of the list that 0215 left must occur exactly once and the new names must not be there yet, or the revision stops. Signature, owner, `SECURITY DEFINER`, pinned `search_path`, `row_security`, grants and the answer (the boolean and the collisions) are unchanged; no row changes. The 0235 runtime keeps working on a 0236 database: it would refuse to insert an archived policy over a saved one (an integrity refusal, nothing written), because the 0236 runtime replaces the saved policy in the import's transaction. `downgrade()` restores the exact text of 0235 under the same conditions. |
| 0237 (accepted source; parent 0236) | The runtime roles execute only the SECURITY DEFINER functions the runtime calls (issue #972). EXECUTE on thirteen definer functions that only other definer functions call, or nothing, is revoked from `app_rw` (so also from `app_worker`); no function, trigger, table or row changes. The 0236 runtime calls none of them directly (sign-in and request checks use the 0138 wrappers). Downgrade grants EXECUTE to `app_rw` again. |
| 0238 (accepted source; parent 0237) | Dunning notice retention follows `issue_date`, including for an unscoped notice that stores an arrears `period_end` (issue #1345, ADR 0012). A notice issued on 01.01.2027 for a period ending 31.12.2026 is retained through 31.12.2035 in both person bindings and the organization retention plan. The revision changes only the date order in `retention_base_until(jsonb)`, with no stored rows or grants changed. Downgrade restores the prior date order. |
| 0239 (accepted source; parent 0238) | The GoBD trigger freezes the identifier of an already confirmed cost entry, including a row without dependent foreign keys (#1377). The revision uses a transaction-local NOWAIT lock and replaces the function definition in place. Draft edits, correction links, technical timestamps, RLS and function privileges retain their existing behavior. Downgrade restores the prior function definition. |
| 0240 (accepted source; parent 0239) | The GoBD trigger freezes the identifier of an already finalized settlement run, including a run without dependent rows (#1378). A transaction-local NOWAIT lock protects replacement of the live function definition. Draft edits, correction links and technical timestamps continue to work under the existing RLS rules. The revision preserves function attributes and privileges. Downgrade restores the exact 0239 definition. |
| 0241 (accepted source; parent 0240) | The GoBD trigger freezes the identifier of an already finalized economic plan, including a plan without dependent rows (#1379). The migration replaces the live function definition under a transaction-local NOWAIT lock and preserves its attributes and privileges. Draft edits, correction links and technical timestamps continue to work under the existing RLS rules. Downgrade restores the exact 0240 definition. |
| 0242 (accepted source; parent 0241) | Adds the scoped lease-end credit guard reader (#977). It checks organization and lease write access before reading limited frozen credit and historical booking evidence. Downgrade drops the reader. No rows or table permissions change. |
| 0243 (accepted source; parent 0242) | Checks the session role and organization before reading a visual extract artifact (#1342). The revision preserves the function owner, security settings and grants. Downgrade restores the exact 0117 function definition. |
| 0244 (accepted source; parent 0243) | Binds the sign-in address lookup to the organization's current administrator (#1362). Adds the definer function `signin_address_taken(uuid,text)`, which answers like `signup_email_registered(text)` only for an `app_rw` session whose organization setting equals its first argument and whose actor is that organization's `OWNER_ADMIN`, and otherwise raises SQLSTATE `42501` with one constant message whatever the address; the invitation and the organization import call it. `app_rw` and `app_worker` lose EXECUTE on `signup_email_registered(text)`, which 0183 had granted; the definer functions of signup, invitation acceptance and provisioning run with their owner's rights and are unaffected. No rows change. Downgrade drops the new function and restores the 0183 grant. |
| 0245 (accepted source; parent 0244) | Reads the engine minor of a finalized statement with any number of digits in the lease-end credit reader `lease_end_credit_inputs` (#1367). Revision 0242 matched `m3.<digit>.0` only, so a statement finalized under m3.10.0 had no minor, was answered as incomplete booking history and every lease end edit after it was refused with „Die Buchungshistorie … ist unvollständig“. The revision replaces the live function in place, so owner, security settings and grants stay and only the pattern changes to `m3.<digits>.0`. Statements of m3.1.0 to m3.9.0 read the same minor as before and nothing is recomputed. Downgrade restores the one-digit pattern, which reads m3.10.0 and later as unknown again; it loses no data. |
| 0246 (accepted source; parent 0245) | In 0245, `organization_retention_plan` planned five edges once before dependency closure. Revision 0246 propagates all five deadlines on each pass (#1293). Bank lines follow confirmed costs, asset report addressees follow finalized reports (IDs read once), frozen Abrechnungsspitze recipients follow statements and frozen unit notice addressees follow issued notices. Ownership history keeps the 0147 property-wide baseline. Only finalized WEG statements and economic plans without usable frozen display names raise rows for owners named on statement lines or plan advances, across the property including corrected rows, regardless of dates. Preview and erasure use these deadlines. Function owner, security settings and grants stay unchanged. Downgrade restores the exact 0245 function. |
| 0247 (parent 0246) | The retention plan raises existing statement lines (annual, tenant and asset report), economic plan lines, resolution links and frozen recipients, and computation receipts to the final end of their respective statement or plan in every dependency pass (#1446). Only the record end rises; person deadlines, existing row eligibility and legal basis stay. The retained receipt's actor follows it through the existing foreign-key closure. The migration replaces only the function definition in place, preserving owner, security settings and grants. Downgrade restores the exact 0246 function. |
| 0248 (accepted source; parent 0247) | Finalized statements retain the payments, earlier statements and vacancy sources their snapshots need (#1451). Only the plan function changes. Downgrade restores its exact 0247 definition. |
| 0249 (parent 0248) | Stores the economic plan of an unscoped owner draft alongside its period (#1439). A composite foreign key keeps it in the same organization and retains the plan while a notice needs it. The issued notice freezes the column. Existing drafts keep null; downgrade refuses while an issued or cancelled notice holds a plan. |
| 0250 (accepted source; parent 0249) | Extends record and person deadlines for retained allocation costs to at least those of their source invoice and its replacements (#1465). No stored rows change. Downgrade restores the 0249 retention function. |
| 0251 (accepted source; parent 0250) | Adds the nullable `(addressee_unit_id, addressee_since)` address of a WEG statement block (#1128 E1), with the paired check and organization-bound unit FK. The finalized-line guard covers both columns. Retention and access read co-owners from frozen blocks. No data backfill. Downgrade refuses populated block addresses and restores the 0250 SQL bodies. |
| 0252 (accepted source; parent 0251) | Caps a raising take-back at the largest of the current countable gross (zero if absent), the highest historical funding capped at each step by withdrawals, negative corrections and payouts then present that still stand, and the funding without any ledger row that any draft still holds or payout such a draft linked, counted only up to the larger of the countable gross and the gross of the item the adjustment names (#1167). `reserve_take_back_ceiling` groups simultaneous movements and leaves existing rows unchanged. Downgrade restores the 0227 guard and drops the reader. |
| 0253 (accepted source; parent 0252) | Drops `user.design_theme` and its check of the retired design choice (#1577). A stored `warm` is discarded, not refused; no other column, row, trigger or function changes. An image before 0253 cannot use the upgraded schema. Downgrade adds the column back with its check and the default `klar`, which every account then reads. |
| 0254 (accepted source; parent 0253) | Adds the Bundesbank base rate of 2.02% effective 1 January 2027 (#415). Downgrade removes only that row. New reminders requiring the removed rate are refused. |
| 0255 (accepted source; parent 0254) | Extends the managed blocker lists in the two declaration review commands (#1593). Upgrade and downgrade preserve recorded resolutions, function ownership and grants. Downgrade restores the former lists. |
| 0256 (head; parent 0255) | Allows the organization import to restore named reserve movements and payouts under the two existing guards (#1506). Every UPDATE of `property` now sets `updated_at` to the transaction time (trigger `zzz_stamp_updated_row`), and no cost item joins a correction chain whose reserve funding is negative (trigger `guard_cost_chain_funding`). No data changes. Downgrade restores both guard definitions and removes the private marker function and the two triggers. |

DDL uses the existing PostgreSQL/Alembic transaction; 0123 also takes financial
and ACL locks with NOWAIT table locks. Contention or unexpected data/function
definitions must abort, not trigger repair/deletion. A rollback-only synthetic
0028→0256 rehearsal compares every old table column/row except the column
that 0253 drops, and the retained RLS flags;
the 0122→0256, 0139→0256 and accepted-source 0140→0256, 0141→0256 and
0142→0256, 0143→0256, 0144→0256, 0145→0256, 0146→0256, 0147→0256, 0148→0256, 0149→0256, 0150→0256, 0151→0256, 0152→0256, 0153→0256, 0154→0256, 0155→0256, 0159→0256, 0160→0256, 0161→0256, 0162→0256, 0163→0256, 0164→0256, 0165→0256, 0166→0256, 0167→0256, 0168→0256, 0169→0256, 0170→0256, 0171→0256, 0172→0256, 0173→0256, 0174→0256, 0175→0256, 0176→0256, 0177→0256, 0178→0256, 0179→0256, 0180→0256, 0181→0256 and 0182→0256 (accepted sources), 0183→0256, 0184→0256 and 0185→0256 rehearsals, and the 0187→0188 rehearsal of the new tables, also
compare existing ACLs, allowing only the explicit organization INSERT/reserve UPDATE revocations and the capability-checked
0159 binding adapter and the 0168 column-level resolution-link grant;
it does not prove live data validity or cross-version runtime compatibility.
The 0253→0256 rehearsal checks the new rate and restores all prior rows on downgrade.
The 0254→0256 rehearsal checks both function bodies, owners and privileges across
upgrade, downgrade and re-upgrade and preserves a settled declaration blocker.
The 0255→0256 rehearsal checks both reserve guard definitions and both new triggers across upgrade,
downgrade and re-upgrade.
The 0251→0256 rehearsal checks existing rows and table security.
The 0252→0256 rehearsal stores `warm` first, checks that column and constraint are
gone and every other `user` column is unchanged, and that the downgrade reads `klar`.
The 0239→0256 and 0240→0256 rehearsals also check that the settlement and economic
plan trigger changes, respectively, preserve privileges and restore their prior
definition on downgrade.
The 0241→0256 rehearsal also checks the lease-end reader's owner, security
settings and runtime grants, then drops and recreates it with no change to
existing rows.
The 0242→0243 rehearsal compares the live content reader definition, security
settings and grants across upgrade, downgrade and re-upgrade.
The 0243→0244 rehearsal compares the raw registration lookup's owner, attributes and grants
and the new function's owner, security settings and grants across upgrade, downgrade and re-upgrade.
The 0244→0245 rehearsal compares the lease-end reader's definition (only the engine minor pattern differs), owner, security settings,
result type and grants across upgrade, downgrade and re-upgrade.
The 0245→0246 rehearsal compares the retention plan function's definition (only the position of four edges, the table of the asset report addressees and the loop's second ownership statement differ), owner, security settings,
result type and grants across upgrade, downgrade and re-upgrade.
Each of the 0246→0247 and 0247→0248 rehearsals compares the retention plan's definition, owner, security settings, result type and grants across upgrade, downgrade and re-upgrade.

### Migration 0183: duplicate sign-in addresses

0183 makes the sign-in address unique across all organizations. While two
accounts of different organizations share one canonical address
(`lower(btrim(email))`), the upgrade refuses, names up to five of the addresses
and changes nothing. It never rewrites rows itself: duplicates are resolved by
hand, as the `app_migrator` role (`compose exec db psql -U app_migrator -d
hausverwaltung`), before the upgrade. Take a backup first
([Backups](#backups)). An instance that imported an organization archive while
the source organization still existed holds such duplicates, because earlier
releases restored every archived account as an inactive placeholder with its
archived address. Deactivating an account does not resolve a duplicate (the
index covers inactive rows too), and no API changes an address.

1. List every duplicate (read-only):

   ```sql
   SELECT lower(btrim(u.email)) AS address, u.id AS user_id, u.organization_id,
          u.is_active, u.password_hash = '!' AS no_credentials, m.role
     FROM "user" u
     LEFT JOIN membership m ON m.user_id = u.id AND m.organization_id = u.organization_id
    WHERE lower(btrim(u.email)) IN (
            SELECT lower(btrim(email)) FROM "user" GROUP BY 1 HAVING count(*) > 1)
    ORDER BY 1, u.organization_id, u.id;
   ```

2. An inactive imported placeholder (`is_active` false and `no_credentials`
   true) cannot sign in and holds no credentials. It gets the non-sign-in form
   `<user id>-<organization id>@imported.archive.invalid` that the import writes
   today. Run this once, in one transaction, as the migrator role:

   ```sql
   BEGIN;
   UPDATE "user" u
      SET email = u.id::text || '-' || u.organization_id::text || '@imported.archive.invalid'
    WHERE u.password_hash = '!' AND u.is_active = false
      AND lower(btrim(u.email)) IN (
            SELECT lower(btrim(email)) FROM "user" GROUP BY 1 HAVING count(*) > 1);
   COMMIT;
   ```

3. Two real accounts of different organizations (active, or with credentials)
   need the owner's decision which organization keeps the address. The other
   account gets a new address chosen with its person; the old address no longer
   signs in to it and password reset mail goes to the new one. One statement per
   account:

   ```sql
   UPDATE "user" SET email = 'new.address@example.test' WHERE id = '<user id from the listing>';
   ```

4. Run the listing again; it must return no rows. Then run the upgrade again.

### Release-target checklist

When adding a migration, update these together in the same release:

1. Add a new revision; never edit a committed migration or remove its downgrade.
2. Update `TARGET`, the explicitly reviewed source revisions in `SUPPORTED`, and
   the exact linear graph check in `backend/app/deployment.py`.
3. Update the accepted head below and the compatibility table above. Review
   `scripts/self-host.sh` and its contract tests for release-specific assumptions;
   the installer migrates to the selected image's Alembic head.
4. Extend `backend/tests/test_deployment_upgrade.py` and its migration setup in
   `backend/tests/conftest.py` to rehearse each supported source revision. Retain
   document/archive coverage and representative older backup fixtures.
5. Run the installer contracts, upgrade/session-review tests, `make lint` and
   `make docs-check`; require the full `make test` gate before merging a release.

## Deployment boundary and accepted head

The reviewed code targets **0256**. `backend/app/deployment.py` retains `TARGET`,
`SUPPORTED`, `release_head()` and the read-only schema/role/runtime checks used
by the migration rehearsals. Those checks accept measured **0028 → 0256**,
**0122 → 0256**, **0139 → 0256**, **0140 → 0256**, **0141 → 0256**, **0142 → 0256**, **0143 → 0256**, **0144 → 0256**, **0145 → 0256**, **0146 → 0256**, **0147 → 0256**, **0148 → 0256**, **0149 → 0256**, **0150 → 0256**, **0151 → 0256**, **0152 → 0256**, **0153 → 0256**, **0154 → 0256**, **0155 → 0256**, **0159 → 0256**, **0160 → 0256**, **0161 → 0256**, **0162 → 0256**, **0163 → 0256**, **0164 → 0256**, **0165 → 0256**, **0166 → 0256** (accepted sources), **0167 → 0256** (accepted source), **0168 → 0256** (accepted source), **0169 → 0256** (accepted source), **0170 → 0256** (accepted source), **0171 → 0256** (accepted source), **0172 → 0256** (accepted source), **0173 → 0256** (accepted source), **0174 → 0256** (accepted source), **0175 → 0256** (accepted source), **0176 → 0256** (accepted source), **0177 → 0256**, **0178 → 0256**, **0179 → 0256**, **0180 → 0256**, **0181 → 0256**, **0182 → 0256**, **0183 → 0256**, **0184 → 0256**, **0185 → 0256**, **0186 → 0256** and subsequent sources in `SUPPORTED` through
**0240 → 0256**, **0241 → 0256**, **0242 → 0256**, **0243 → 0256**, **0244 → 0256**, **0245 → 0256**, **0246 → 0256**, **0247 → 0256**, **0248 → 0256**, **0249 → 0256**, **0250 → 0256**, **0251 → 0256**, **0252 → 0256**, **0253 → 0256**, **0254 → 0256** and **0255 → 0256**. Unknown, missing, multiple or intermediate revisions are rejected. These are code and
rehearsal boundaries, not a measurement of a running installation.

The portable installer and hosted workflow run the selected image's
`alembic upgrade head`; they do not invoke the narrower `SUPPORTED` preflight.
Before an upgrade, measure the installed schema, review compatibility and retain
an independently verified database/document backup plus the private config and
previous immutable image. No automatic downgrade or runtime rollback is provided.
Retained attachments and financial provenance can deliberately prevent a lossy
downgrade; never delete originals or disable guards to force it.

Production changes require a separately authorized operator window. Editing this
runbook, changing the target or passing local rehearsals does not authorize SSH,
secret access, deployment or a production restore. A later release needs its own
compatibility and recovery plan; an older image is not a schema rollback.

### Recovery across schema versions

Recovery requires a separately authorized window:

1. Stop the API and any workers. Preserve the failed database/documents and the
   pre-upgrade backup, especially uploads or writes made after the new API started.
   Prefer a reviewed forward repair when it preserves those later writes.
2. Verify the complete database/document pair and original private config. For
   manual snapshot recovery, restore the dump with
   `pg_restore --exit-on-error --single-transaction` into an operator-provided
   **empty recovery destination** with the original separated roles. Never use
   `--clean`, downgrade, reset or volume removal against the live installation.
3. Restore documents using the matching backup format described above. For a
   `documents.tar.gz` archive, the reviewed image's
   `python -m app.deployment restore-documents <empty-staging-directory>` reads
   gzip-compressed tar on stdin and refuses nonempty targets, links and traversal.
   The hosted server's `documents.tar` is uncompressed and uses its manual
   recovery procedure. Never promote failed staging output; verify referenced
   originals, byte identity, source revision and role separation in recovery.
4. Select an immutable runtime matching the recovered schema. Reconcile later
   writes and accept recovery before switching storage/runtime. Start the API
   and verify `/api/health/ready` before any workers. Never run old and new
   consumers together.

The synthetic dump/document rehearsal runs with
`make test-backend PYTEST_ARGS="-q tests/test_deployment_upgrade.py"`, which owns
the shared test DB lock. It restores only a unique synthetic schema in existing
`infra-postgres-1` at `127.0.0.1:55432` and temporary synthetic document files;
it does not prove a complete production restore.

## Request IDs and optional error tracking

Request correlation is always enabled, including when error tracking is off.
Every HTTP response carries `X-Request-ID`. An incoming value is accepted only
when it contains 8–128 ASCII letters, digits, dots, underscores or hyphens;
otherwise the app generates a UUID. Do not put personal data into request IDs.
Generic exceptions return
`{"detail":"Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber.","request_id":"…"}`;
HTTP 5xx exceptions keep their existing detail and headers and add `request_id`.
HTTP 4xx bodies are unchanged. The existing frontend error messages show the
header ID on server failures. No request IDs are added to URLs or stored in the DB.
Explicit status responses such as readiness `503 {"status":"unavailable"}`
retain their bodies, carry the header and do not generate exception events.
Raised HTTP 503 exceptions (for example, disabled features) also retain their
detail and headers, add the request ID and produce a WARNING without a tracker
event. Only unhandled exceptions and raised HTTP 500 exceptions are reported
and logged at ERROR; other raised HTTP 5xx exceptions produce a WARNING.

Log lines include `request_id=<id>` across the API, services and database layer.
Worker processing uses the durable job/import ID in that same field; startup,
idle and other records outside a request/job use `-`. On an authorized portable
installation, an operator can find a reported ID without starting the stack:

```sh
docker compose --project-name verwalino --env-file .env.selfhost \
  -f infra/docker-compose.yml logs --no-color app | rg --fixed-strings 'request_id=REPORTED_ID'
```

Error reporting is **off by default**, including self-host. These optional keys
are read from the process environment of the API and of every worker (or its `.env`):

| Key | Default | Meaning |
| --- | --- | --- |
| `HV_ERROR_TRACKING_DSN` | empty | Empty disables SDK initialization and tracker transport. A nonempty Sentry-compatible project DSN opts in. Keep it in operator-managed secrets. |
| `HV_ERROR_TRACKING_ENVIRONMENT` | `selfhost` | Deployment label, e.g. `hosted-production`; never a person's or organization's name. |

`docker-compose.prod.yml` and `infra/docker-compose.yml` forward both keys, with the
defaults above, to the API and to every worker service (production: `worker`,
`invoice-worker`, `inbox-worker`; portable: `declaration-worker`, `inbox-worker`).
Production reads them from its protected env file or the invoking environment. The
portable installer does not accept them in `.env.selfhost`; export them in the shell
that runs `scripts/self-host.sh`, like `HV_RELEASE_ID`. Compose applies a changed value
when it recreates the services.

A worker reports a job at most once, on its first failure: a job recorded as
`processor_failed` or `inspector_failed` (the isolated child crashed or returned
unusable output, or its wrapper raised), a declaration `PIPELINE_ERROR` or unexpected
worker error, or any other exception that aborts the job. Tags are `worker`
(`intake_inspection`, `intake_extraction`, `outbox`, `invoice_extraction` or
`declaration_import`), `job_id` and, for the two processor codes, `error_code`;
`request_id` carries the same job ID as in the log lines. The event holds the exception
type and stack but not the exception message or any breadcrumb, because parsers,
providers and libraries can put document fragments there, and no job payload. A retried
job reports again for each failed attempt with the same `job_id`. Timeouts, unsupported
or invalid documents, integrity mismatches and failures before a job is claimed
(database outage, organization discovery, readiness) stay in the logs and the job record.
The inbox worker runs only on the internal `backend` network because it handles untrusted
documents; its events arrive only if the DSN host is reachable from that network. The API, the
declaration worker and the production invoice worker (network `egress`) deliver otherwise.

For the hosted offer, use **self-hosted GlitchTip** as the Sentry-compatible
tracker. Provision its project, access controls, retention and TLS separately,
then supply its DSN to the API process. No external SaaS account is required by
the application. Events carry `request_id` and, after session validation,
`organization_id` (UUID only). Filter tracker events by the `request_id` tag
using the reported ID to find the event matching a response or log line.
Release is `HV_RELEASE_ID` from the **process environment**, otherwise app version
`0.1.0`. The production Compose label alone does not set that environment variable;
image labels/digests are not discovered at runtime. Portable Compose forwards an
exported `HV_RELEASE_ID`; it is not an accepted `.env.selfhost` setting.
The SDK uses FastAPI/Starlette integrations, explicit `data_collection` controls,
at most ten breadcrumbs and no performance tracing. Error-event probability is
fixed at `1.0` in `core/error_tracking.py`: every eligible error is sent while
tracking is enabled. User identity, cookies,
bodies, query parameters, SQL values, frame locals and source context are not
collected. The machine hostname (`server_name`) is omitted. Duplicate exception
reports are suppressed; a failed response stream is reported once with its ID
and remains an incomplete response.
See the [Sentry Python configuration options](https://docs.sentry.io/platforms/python/configuration/options/)
for the SDK settings.

Before sending, a shared pure scrubber removes request bodies, cookies, user
objects, stack locals and source snippets. Request headers are dropped except
`content-type`, `content-length`, `accept`, `user-agent` and `x-request-id`
(case-insensitive); their retained values are scrubbed too. Filtering reaches
tags, `extra`, contexts and breadcrumb messages/data at every level. Postgres `DETAIL:`, `HINT:`,
`Failing row contains (...)` and `Key (...)=(...)` lines are removed while the
constraint name and SQLSTATE in the error summary remain.
It masks email addresses, compact/space/hyphen-grouped IBANs (either case; also IBANs with
dots between the groups or glued to a preceding word, which are masked only when the country code
is in the SWIFT IBAN registry, the length is that country's and the ISO 13616 checksum holds),
phone shapes (international prefix, leading zero or separators, also right before a
sentence-final period or after a period that follows a letter, such as `Tel.`; a run of
phone characters is masked to its end however long it is; a
decimal or version number such as `1.2345678` is no phone shape), recognizable German
street addresses (`straße`, `strasse`, `str.` plus house number), surname-first
names, names with particles and accented capitals, and structured owner/key
values. Generic capitalized multiword names are masked only in error contexts;
HTTP reason phrases, ISO dates and digit runs without a phone shape are preserved.
Bearer/signed session tokens and labeled passwords/secrets are masked as well.
Query-string values are redacted, including URLs in exception messages and
breadcrumbs. Masks use `[redacted:email]`,
`[redacted:iban]`, `[redacted:phone]`, `[redacted:address]`, `[redacted:name]`,
`[redacted:token]`, `[redacted:password]`, `[redacted:header]` and `[redacted:query]`.
The same text scrubber filters formatted messages and tracebacks **only at
ERROR and above** (the 500/unhandled-error paths). `uvicorn.access` receives
correlation IDs without text scrubbing, regardless of level. INFO/WARNING log text
is unchanged; copies sent as tracker breadcrumbs are scrubbed as error context.
Each scrubbed string is limited to 8,192 input characters. Tracebacks retain the
last complete lines within that limit so the final error line survives. An
overlong final line, and other text, retain the first 8,192 characters. Omitted
text is marked with `[truncated]`. Patterns use bounded tokens and
linear scanning. SQLAlchemy hides bound parameters. Correlation IDs are
preserved, and `weasyprint`/`fontTools` emit only WARNING and above.

Authenticated names/email and the organization's person directory are not
available in the request context and are not fetched for reporting. Name masking
is pattern-based: in error contexts it can mask ordinary capitalized phrases
and miss unusual or unlabelled single-word names. Other unrecognized free text may still be personal data;
keep exception messages structural and never intentionally log documents or
request bodies.

## Feature operating notes

T43 adds a staffel generator using the existing append-only rent history; no
migration or new environment setting is required. Local validation does not
change any production gate or authorize deployment. The UI is a calculation aid,
not execution or legal approval of a rent agreement.

T44 adds index-rent preview/adoption over the same history, without a migration,
external VPI service or new credentials. Entered receipt dates are operator data,
not delivery evidence; the calculation aid neither generates nor sends notices.
The production gate and authorization boundary remain unchanged.

T45 provides separate heating/hot-water pools and explicit tenant/WEG-owner
context. T46 adds an opt-in internal BK calculation using unit-meter boundaries
or explicit manual slice quantities; external statements remain the default.
No new environment setting or migration is required by these features.
Saved draft intent, actual meter provenance and the PDF calculation are retained
in the existing snapshot path; finalized originals are never recomputed.
Missing/ambiguous readings fail closed rather than selecting an estimate.
This local validation does not change the production gate or authorize deployment.

### Dunning settings and statutory base rates

Administrators manage fees and automatic interest under **Mahnungen → Mahneinstellungen**.
The runtime reads the global statutory catalog seeded by migration 0174 and extended by later revisions (0254). Each release that
adds a half-year rate verifies it against the Bundesbank publication. See
[Default interest on dunning notices](docs/m6-zahlungen-mietkonto.md#default-interest-on-dunning-notices).

## Inbox worker

Both Compose files define `inbox-worker`, using the same app image, isolated
`app_worker` connection (`HV_DATABASE_URL_WORKER`), `restart: unless-stopped`
and worker entrypoint pattern as `invoice-worker`. `HV_WORKER_KIND=workflow_runner`
selects the existing runner; `--all-organizations` schedules only its default
intake inspection (with the malware gate) and internal delivery stages: it has no extraction stage and never reads a
document with a model (the declaration worker runs that, [below](#inbox-documents-and-the-organizations-models)). It has no
provider key/egress, session secret, exposed port, web/review role or migrator credential.
Documents and ClamAV signatures are read-only; the root filesystem is read-only,
capabilities are dropped and processing uses bounded temporary storage. The
130-second stop grace period allows bounded processing to drain. The inbox
container is capped at 4 GiB; the isolated inspector has a documented 3 GiB address
space cap, accommodating the [official signature engine's memory requirements](https://docs.clamav.net/manual/Installing/Docker.html#memory-ram-requirements).
Startup and
`python -m app.workers.workflow_runner --healthcheck` fail closed when local
scanner/storage or worker-role/queue access is unavailable. Healthchecks use
`sigtool --info` to verify official archives without loading a second signature
engine alongside a job; startup additionally scans a synthetic XML probe through
the bounded inspector. Neither claims work. See the [flow and review commands](docs/operations/inbox-review-chain.md).

The image includes ClamAV and Poppler. **Before enabling the
worker**, provision a host directory of official, current ClamAV signatures
(using the host's `freshclam` installation), readable by uid 10001. Maintain
updates on the host; the worker has no network updater. Set
`HV_CLAMAV_DATABASE_DIR` to that absolute directory for Compose; the default is
`./clamav` beside the Compose file. Compose refuses a missing bind source and
the worker refuses an unusable signature database. Do not put signatures in the
document volume or bypass scanning. This deployment path is documented in
`.env.example`; the container receives `HV_CLAMAV_DATABASE_DIR=/var/lib/clamav`
and `HV_DOCUMENT_STORAGE_ROOT=/data/documents`. For host development, export
`HV_CLAMAV_DATABASE_DIR` pointing to the host's signature directory before
launching `scripts/dev-local.sh` (otherwise `/var/lib/clamav` is used).

Portable installations leave the worker **off by default**, under profile
`inbox`. After the existing installer has completed migrations and app readiness,
an operator can start just the worker from the reviewed checkout. For local HTTP:

```bash
VERWALINO_COOKIE_NAME=hv_session VERWALINO_COOKIE_SECURE=false \
VERWALINO_ALLOWED_HOSTS=localhost,127.0.0.1 \
HV_CLAMAV_DATABASE_DIR=/absolute/path/to/clamav \
docker compose --env-file .env.selfhost -f infra/docker-compose.yml \
  --profile inbox up -d --no-deps inbox-worker
```

For HTTPS use `VERWALINO_COOKIE_NAME=__Host-hv_session`,
`VERWALINO_COOKIE_SECURE=true` and
`VERWALINO_ALLOWED_HOSTS=your.domain,localhost,127.0.0.1` instead. Use the same
private config, Docker context and reviewed image as the app. These commands
are operator instructions, not authorization to run the portable or production
stack in a development session. The installer deliberately clears caller
profiles; `COMPOSE_PROFILES=inbox self-host.sh start` does not enable the worker.
Do not add `HV_CLAMAV_DATABASE_DIR` to `.env.selfhost` (its key allowlist is strict).
Installer `start` stops an existing inbox worker before migration; `stop` also
stops it. The worker stays off until the operator restarts it after app readiness.
Before migrations or upgrades outside the installer, stop it with the same
Compose/config selection and `--profile inbox stop inbox-worker`.

The production definition is not profiled; provision its signatures and start
the service only as part of a separately reviewed deployment. Adding the service
to a file does not start it on an existing deployment. The local launcher starts
the invoice worker, the declaration worker (which runs the inbox's extraction stage, with its invoice switch off like
production's) and, when its healthcheck passes, the inbox worker on the test
DB; the inbox worker uses the host ClamAV installation.
No new configuration switch or provider setting is introduced.

### Inbox documents and the organization's models

**Unstructured inbox documents are no longer read locally (0198, issue #501).** Earlier releases read a scanned PDF, a PNG or a
JPEG of the inbox with Tesseract and a local pattern matcher. Now such an original is read by the organization's own two models
(„Dokumente einlesen“ and „Informationen extrahieren“), page by page of each logical document, exactly as an invoice is
([Invoice worker](#invoice-worker-t10)): only after the organization's AI import switch, key, both models and a provider
confirmation that **names inbox documents** (text version 3; on an installation whose operator set `HV_INVOICE_EXTRACTION_ENABLED=false`, version 4, which names
declarations and the inbox but no invoices). Nothing is turned on by the upgrade. An
organization that confirmed an earlier text keeps what that text named (its declaration import, and its invoices if the text
named them) and is asked **once more, without entering its key again**, in Einstellungen; until then its inbox documents are
retained with the reason `ai_inbox_confirmation_missing`, nothing is sent, and the established retry (**Auswertung erneut
anfordern**) works once the cause is removed. Without opt-in, models, key or budget, or on a provider failure, the original is
kept, nothing is applied and the screen says what happened in German; people enter the values by hand. XRechnung and ZUGFeRD
originals are still read locally and never sent. Requests are metered in `invoice_model_call` (0198 adds its inbox attempt
column) and count towards the organization's monthly limit; what a document consumed is on its source page („Verbrauch der
KI-Verarbeitung“).

**Which process runs it.** In every stack the **declaration worker** runs the inbox's extraction stage and no other process does
(`core/invoice_claimant.py`, the same place that decides which worker claims invoices): `worker` in `docker-compose.prod.yml`
(whose invoice switch is fixed to `false` because that stack has a dedicated invoice worker; the inbox stage does not depend on
the switch), `declaration-worker` in `infra/docker-compose.yml` (self-hosted installations and the hosted server) and in
`infra/docker-compose.staging.yml`. It already had everything the stage needs, so **no Compose file, network, key or limit
changed**: the document mount it reads, the worker database role, the session secret the organization's key is stored under,
the route to the provider and the PDF renderer. The `inbox-worker` keeps its privileges: no session secret, no egress, documents
read-only; its runner has no extraction stage. Operationally this means: while no declaration worker runs, an inbox document
stays queued (nothing fails and nothing is sent), and the inbox worker alone never ends a document with `ai_key_unreadable`.
The local launcher (`scripts/dev-local.sh`) now also starts a declaration worker for this stage.

**A multipage original waits for the division.** An upload of more than one page is not sent as a whole: after the file
inspection and, for an unstructured original, the local parse, its documents wait (status `awaiting_split`, no provider is
built, nothing is sent) until a reviewer has divided the original into documents or confirmed it as one document on the source
page („Seiten zu Belegen zusammenstellen“, the existing source partition); then each document is read and extracted on its own,
with only its own pages, and the unsplit whole is never sent after the split. A single page is processed at once; a structured
e-invoice needs no such decision. The wait uses none of the three attempts of the document (an attempt counts only when it made a
provider request). Migration 0198 (the one revision of
this change) holds the new status and its functions; downgrading it queues a waiting document again. The image
no longer contains Tesseract ([#502](https://github.com/itskeKs/verwalino/issues/502), [below](#tesseract-is-removed-issue-502)), and no
new configuration key exists.

## Invoice worker (T10)

The `invoice-worker` service in `docker-compose.prod.yml` belongs to the owner's
local production configuration and is covered by
`tests/test_invoice_extraction_worker.py`. It adds no migration of its own (the ledger of its model
requests is revision 0197; since 0198 the same ledger serves the inbox).
**The portable stack, including the hosted server, and staging do not start this worker: there the declaration worker
processes invoices** ([below](#invoice-processing-in-the-portable-stack)). In this file the declaration worker `worker`
has `HV_INVOICE_EXTRACTION_ENABLED` fixed to `false`, so this service is the only process that claims invoices here.

The service uses the same immutable app image and existing `documents` volume,
mounted **read-only**. It receives `HV_DATABASE_URL_WORKER` (`app_worker`),
local storage/worker settings and `HV_INVOICE_EXTRACTION_ENABLED` (default true,
shared with the API), and, to call the organization's provider like the declaration worker,
`HV_SESSION_SECRET` (the organization's key is stored encrypted under it). It joins
the networks of the declaration worker and no others: `backend` for the database and the non-internal
`egress` network for provider HTTPS, with the same gateway priorities, so its egress is not wider than the
declaration worker's. No provider key is configured on the service: the key is the organization's, read from
the database and used only when the organization's AI import switch, confirmed key and models allow it
(structured invoices never reach a provider). It has no published ports, Traefik, web/review connection or
migration credential.
Non-root/read-only execution, dropped capabilities, bounded tmpfs/memory/processes
and `no-new-privileges` remain enforced. Init plus a 130-second stop grace period
allow the bounded extractor to drain on SIGTERM; a canceled job retains its lease
for the existing fenced recovery path. Original bytes are never rewritten.

`python -m app.workers.invoice_extraction --healthcheck` checks the isolated worker
role, queue access, readable document storage, temporary storage and the PDF renderer
(`pdftoppm`) without consuming jobs or calling a provider; it needs **no Tesseract**. Startup fails closed if the
check fails. Normal processing discovers organization IDs each polling round;
source/principal RLS checks still apply to every claim and completion. A failure
in one organization is logged without source content and does not stop the others.
`--organization UUID` may be repeated to restrict processing; `--once` returns
nonzero on an iteration failure. Retry/lease budgets and human review are unchanged.

**What an invoice costs and when it is sent.** An unstructured PDF is sent to the organization's provider
only when its AI import switch, key and extraction model allow it and its provider confirmation names invoices (text
version 2 or 3; an organization that confirmed version 1 keeps its declaration import and is asked once more for invoices,
and nothing is sent until then; an installation with `HV_INVOICE_EXTRACTION_ENABLED=false` shows and records version 4, which names
the inbox but no invoices, so a confirmation given there does not cover them if processing is switched on later). The switch,
key and confirmation are read again before every request, so turning them off stops a running invoice before its next
request. **On upgrade, an organization without the opt-in no longer gets a locally read proposal for a PDF with a text
layer: it ends without one and is entered by hand; structured invoices (XRechnung, ZUGFeRD/Factur-X) are unaffected.**
A scan also needs the reading model „Dokumente einlesen“. Per attempt an invoice is
bounded to 10 pages, 60,000 characters (no further page is read once the text so far passes it), 300,000 input and
64,000 output tokens and 0.25 USD (documented constants, no keys), every request is reserved and settled in `invoice_model_call` and counts towards the organization's monthly
limit, and a retry reads and pays for the pages again because page transcripts are not stored. The ledger is not part of
the organization export. See [invoice extraction](docs/operations/invoice-extraction.md).

For a **local synthetic test only**, use the launcher and the dependencies
documented in the [development environment setup](CONTRIBUTING.md#development-environment).

In another terminal run `node scripts/acceptance/t10_invoice_worker_browser.cjs`
with `HV_PLAYWRIGHT_PACKAGE`/`HV_CHROMIUM_EXECUTABLE` pointing to installed tools
when necessary. It logs in as the synthetic local test admin, uploads a generated
structured invoice (XRechnung XML) through the UI, waits for real worker extraction and checks **119.00 EUR /
2025-06-01**, unchanged source identity and no cost adoption/release. A structured invoice needs no provider, key or
model; reading an unstructured PDF does and is covered by the offline-provider twin
([invoice_model_processing.feature](features/journeys/invoice_model_processing.feature)). The script blocks
external requests and non-login/upload writes. No
extraction override, API/SQL fixture write or saved report is used by the check.

## Invoice processing in the portable stack

The portable stack (`infra/docker-compose.yml`: self-hosted installations and the hosted server) and staging
(`infra/docker-compose.staging.yml`) start no invoice worker. Their `declaration-worker` also processes invoices: after
each step of the declaration import it claims and processes at most one waiting invoice, with the code, leases, bounds
and metering of the [invoice worker](#invoice-worker-t10). No new service, network or key: the worker already had the
worker database role, the document mount, the session secret, the PDF renderer and the provider route, and keeps its
limits (768 MiB, one CPU), and the same loop gives the inbox's extraction stage its turn
([inbox documents](#inbox-documents-and-the-organizations-models)). Which process processes invoices is decided once, in `core/invoice_claimant.py`
([invoice extraction](docs/operations/invoice-extraction.md#worker-and-deployment)).

The one switch is `HV_INVOICE_EXTRACTION_ENABLED`, **on** by default; the app and the declaration worker read the same
value. To switch invoice processing off, export `HV_INVOICE_EXTRACTION_ENABLED=false` in the shell that runs
`scripts/self-host.sh` (it is not a `.env.selfhost` key, like `HV_RELEASE_ID`; export it on every run that recreates the
services, `start` and `update`; the staging Compose file reads the same variable from the environment it is run with). Then nothing is claimed, an uploaded invoice
says the automatic processing is switched off, and the settings card names no invoices.

What an operator who upgrades needs to know:

- Nothing is sent because of the upgrade. An unstructured PDF reaches an organization's provider only after that
  organization's own opt-in: its AI import switch („Teilungserklärungen importieren sowie Rechnungen und Dokumente im
  Posteingang auswerten“), key, models and the provider confirmation with the text that names invoices (text version 3, which
  names the inbox as well).
- An organization that confirmed the earlier text (version 1, declarations only) keeps its declaration import; its
  invoices stay on the host (`ai_invoice_confirmation_missing`) until an administrator confirms once more in
  Einstellungen. Structured invoices (XRechnung, ZUGFeRD) are read locally and never sent, and now also get a proposal
  here.
- Invoices uploaded before the upgrade keep the status they have (processing switched off); they are not queued
  retroactively. **Verarbeitung erneut starten** on the invoice page queues one.
- Without the opt-in a PDF with a text layer ends without a proposal (`ai_import_disabled`) and the amounts are entered
  by hand; nothing is read by a local pattern matcher any more.
- An invoice and a declaration import never run at the same time in one worker; each delays the other by at most its own
  duration (an invoice is bounded to 10 pages and 120 seconds of local work).

## Optional document SMTP (T47; no deployment authorization)

Outbound mail is disabled unless `HV_SMTP_HOST` and `HV_SMTP_FROM` are supplied.
Set `HV_SMTP_PORT` explicitly for the chosen service (default 587).
`HV_SMTP_SECURITY` defaults to `starttls`; `tls` is also supported and certificate
verification remains enabled.
Authentication requires both `HV_SMTP_USERNAME` and secret `HV_SMTP_PASSWORD`.
`HV_SMTP_TIMEOUT_SECONDS` defaults to 15 (1–60). No real credentials, recipients,
sender domain or delivery authority are assumed by the application or this document.
Keep credentials in operator-managed secrets, not the repository.

For a **local synthetic test only**, run:

```sh
HV_DOCUMENT_STORAGE_ROOT="$(mktemp -d /tmp/hv-t47-documents.XXXXXX)" \
HV_SMTP_HOST=127.0.0.1 HV_SMTP_PORT=11025 \
HV_SMTP_FROM=verwaltung@example.invalid HV_SMTP_SECURITY=plain \
scripts/dev-local.sh
```

Then run `node scripts/acceptance/t47_mail_browser.cjs` in a second terminal with
the local Playwright package available. That script owns a loopback-only SMTP
receiver, accepts only `tenant@example.invalid`, never forwards mail, and closes
SMTP/browser resources in `finally`. Stop the launcher afterward. Unencrypted
SMTP is refused outside loopback or with credentials.

SMTP and database commits are not atomic: the application commits an append-only
prepared attempt and exact PDF storage reference **before** contacting SMTP, then
records acceptance/failure/unknown separately. A crash may leave `prepared` even
if SMTP accepted DATA. Never automatically resend unknown/open attempts. Check the
operator's SMTP logs before deliberately creating a new attempt; Message-ID and
request key aid investigation but do not guarantee recipient-side deduplication.
SMTP acceptance is not delivery or legal receipt. Retained PDFs require the same
storage retention as other originals; do not delete them. No migration or change
to the production gate is introduced.

## Saved letter originals (T48; local head 0132 only)

Migration **0132** adds tenant-protected `letter_template` and immutable
`letter_document` rows. It refuses downgrade while either table is populated;
never erase templates/originals or disable guards to force rollback. The
transactional migration test exercises real down/up operations with existing
rows and compares old data, RLS/ACLs, policies, triggers and function definitions.
The existing document storage must retain issued PDFs; downloads read those
bytes with SHA-256 validation, not a rerendered template. No new credentials or
environment settings. For synthetic UI acceptance use `scripts/dev-local.sh`
with a fresh `/tmp` `HV_DOCUMENT_STORAGE_ROOT`, then
`node scripts/acceptance/t48_letters_browser.cjs`; stop the launcher afterward.
No email is sent by that script. Production changes follow the
[deployment boundary](#deployment-boundary-and-accepted-head).

## DATEV file export (T49)

No DATEV credentials, network transmission, environment defaults or schema changes
are introduced by T49 (implementation head **0132**; T50 adds **0133** below). Configure SKR03/SKR04,
adviser/client identifiers, fiscal year, account length and every bank/payment/
category counterpart explicitly in the UI for each export. Only reviewed gross
accounts **without tax automation** are supported; no automatic VAT split/BU keys.
UTF-8 with BOM follows the official DATEV manual-import/EXTF specification; the
legacy KrStaPv route does not support Unicode. Target-importer acceptance was
not exercised and is not claimed. Files are full current-state projections, not
incremental/deduplicated imports; repeated or overlapping imports require manual
reconciliation. Never treat file download as successful DATEV processing.
For synthetic Q1 acceptance use the existing local launcher with fresh `/tmp`
storage and `node scripts/acceptance/t49_datev_browser.cjs`, then stop it. No
production access, promotion or deployment is implied.

## Offline SEPA rent file (T50; local head 0133)

Migration **0133** adds source-protected `sepa_creditor` and `sepa_mandate` with
FORCE RLS, financial/ACL input locks and immutable consent identity. Downgrade
refuses populated SEPA tables; never delete consent/history to force rollback.
The actual rollback-transaction test checks 0133→0132→0133 against existing rows,
RLS/ACLs, policies, triggers/functions and an unchanged issued letter PDF.
Deployment follows the [accepted head and recovery boundary](#deployment-boundary-and-accepted-head).

No bank credentials, transmission process or payment booking is introduced.
Configure actual creditor ID, bank agreement and externally retained signed tenant
mandates explicitly; do not infer consent from an IBAN. Source identities and
bank changes require renewed checks. Download is not execution and must not
advance FRST/RCUR or actual collection history. Repeated bank uploads can duplicate
collections. Confirm bank acceptance/profile and actual prenotification externally.
The runtime ships the unchanged EPC CORE pain.008.001.08 XSD and uses `lxml` locally;
no schema/network lookup or bank connection is performed by export.

Synthetic acceptance only: start `scripts/dev-local.sh` with fresh `/tmp`
`HV_DOCUMENT_STORAGE_ROOT`, then from repository root run
`HV_PYTHON="$PWD/backend/.venv/bin/python" node scripts/acceptance/t50_sepa_browser.cjs`.
The script uses only public synthetic IBAN/creditor vectors, no real consent/funds,
validates two actual browser downloads with original ISO and EPC schemas, and
never submits a file. It permits only the launcher's local Vite HMR WebSocket;
other sockets/external targets are blocked. Stop the launcher afterward.

## CSV master-data import (T51; local head 0134)

Revision **0134** adds immutable, actor/org-scoped `master_import_batch` metadata
with FORCE RLS and SELECT/INSERT-only application grants. Populated downgrade
refuses removal; never erase import history to force rollback. The actual
0134→0133→0134 rollback-transaction test compares existing data, relation rights,
policies, triggers/functions and an unchanged issued letter PDF. Production
changes follow the [deployment boundary](#deployment-boundary-and-accepted-head).

No new credentials or storage service. CSV inputs are UTF-8, semicolon-delimited,
limited to 256 KiB/500 rows with a bounded JSON envelope. Preview never publishes
source grants or writes records. Application is an atomic live-writer operation;
explicit audiences use the existing publication lock and canonical source checks.
Only result identities/counts, not raw CSV/contact fields, are retained per batch.
For synthetic UI/download acceptance use `scripts/dev-local.sh` with fresh `/tmp`
storage, run `node scripts/acceptance/t51_master_import_browser.cjs`, then stop it.

## Monthly dashboard rent KPIs (T52)

No migration, credentials or background job. The read-only dashboard endpoint uses
the existing complete property/source/contact and MIET accounting-scope admission,
financial-input lock and booked-payment computation context. A selected scope must
cover the relevant complete lease history; incomplete coverage is not clipped.
Synthetic UI acceptance uses the isolated local launcher and
`node scripts/acceptance/t52_dashboard_kpis_browser.cjs`; stop it afterward.
Production changes follow the [deployment boundary](#deployment-boundary-and-accepted-head).

## Selected dunning batches (T53; local head 0135)

Revision **0135**, after unchanged 0134, retains immutable actor/org/request-scoped
`dunning_batch` result identities. FORCE RLS and SELECT/INSERT-only grants prevent
rewriting or deleting completed batches; a populated downgrade refuses removal.
The protected 0135→0134→0135 test compares all existing rows, relation rights,
policies, triggers/functions and an issued letter PDF inside an outer rollback.
Do not erase history to force rollback. Production changes follow the
[deployment boundary](#deployment-boundary-and-accepted-head).

No new credentials or sending service. Preview/apply reuse live source/contact and
MIET preparation rights, ACL → financial → request locks, and one HTTP transaction.
Source changes require a fresh preview; uncertain responses retry the same request,
not a new batch. Only selected drafts are created, never issued or sent. Synthetic
UI acceptance uses [the dunning batch browser feature](features/dunning_batch.feature)
via `make test-browser`, which owns and stops its isolated local app stack.

## Previous-year plan proposals (T54; no new migration)

This feature adds no migration beyond **0135**. Existing draft JSON retains
`draft_inputs` and retained source identifiers/digest in `previous_actuals`;
normal computation/finalization preserves that provenance and the existing
coverage checks. No OCR worker, bank operation, mail or automatic finalization.

Prior-year READ and destination-year PREPARE are checked independently before a
local explicit context switch; complete source disclosure precedes enumeration.
Current confirmed signed gross costs use inclusive service-period day proration,
not the invoice-date year used by the separate accounting report. Reserve proposals
remain separate. Existing sources and finalized originals are untouched; no schema
or new environment credential is required. Repeat the synthetic UI flow with the
isolated launcher and `node scripts/acceptance/t54_previous_plan_browser.cjs`, then
stop app/browser. The manual invoice path remains independent of automatic
invoice extraction; the local launcher now also starts the T10 worker. Unknown
create outcomes require checking the plan list, not retrying creation automatically.

## Editable master metadata (T55; local head 0136)

Revision **0136** adds bank/vendor `is_active` and nullable property construction
 year/Decimal total area. Existing accounts/vendors remain usable; no balance or
invented building facts are added. Own additive SQL triggers serialize source
changes, prevent rewriting used IBAN/BIC and reject new inactive references.
Exact historical Storno pairs remain possible; old RLS policies/functions stay
unchanged. Populated lifecycle/building facts block downgrade rather than vanish.
The actual rollback-protected 0136→0135→0136 test compares old-column data,
relation rights, policies, triggers/functions and an issued PDF. Deferred
constraints are executed, not disabled. No new credentials or external operation.

The synthetic UI-only acceptance uses `scripts/dev-local.sh` with isolated `/tmp`
storage and `node scripts/acceptance/t55_master_data_browser.cjs`; stop app/browser
afterward. Production changes follow the
[deployment boundary](#deployment-boundary-and-accepted-head).

## User administration and session invalidation (T57; revisions 0138–0139)

Revision **0138** adds a nonnegative session generation, its own invalidation/ACL
triggers and narrow versioned auth wrappers; existing auth functions and policies
are unchanged. Password hash changes and deactivation invalidate existing cookies;
reactivation cannot restore them. Legacy cookies mean generation zero, not a
wildcard. Admin API writes revalidate under an exclusive tenant ACL lock before
row locks. Audit events contain no passwords, hashes or session generations.

Downgrade refuses positive generations rather than resurrecting revoked sessions.
The real rollback-only 0138→0137→0138 test compares old rows/security objects and
issued PDF bytes. Only the DDL-owning migrator can prepare the new counter for a
rollback-only rehearsal; app_rw cannot alter it. Disposable-test cleanup is
explicitly database/role-guarded, not a production downgrade bypass.

Revision **0139** grants only `app_validate_session_versioned(uuid,uuid,integer)`
execution to the isolated `app_review` role, not either password lookup. The real
0139→0138→0139 round trip retains all data, RLS/policies/triggers, function
definitions and other ACLs, including issued PDF bytes; the normal Alembic CLI
round trip also passed. Authenticated generation is carried unchanged through
short knowledge-query transactions and prior-year plan admission.

Production changes follow the [deployment boundary](#deployment-boundary-and-accepted-head).

## Unused master deletion (T56; local head 0137)

Revision **0137** adds only an authorized read-only reference inventory and an
internal exact-UUID JSON matcher. No table data, old RLS policy or DELETE grant
is changed. Actual deletion remains invoker/RLS-bound, requires a returned row
and executes deferred constraints before HTTP 204. Physical references including
CASCADE edges, immutable receipts, source evidence, audit and snapshot references
prevent deletion. The real rollback-protected 0137→0136→0137 test compares all
existing rows/security objects and an issued letter's exact PDF bytes.

Run `uv run pytest tests/test_master_delete.py` on the disposable test database.
The UI acceptance uses the prescribed isolated launcher and
`node scripts/acceptance/t56_master_delete_browser.cjs`; stop app/browser afterward.
Production changes follow the [deployment boundary](#deployment-boundary-and-accepted-head).

## Declaration-worker network boundary

The portable stack, including the hosted server, ships the `declaration-worker`
service; import and Q&A stay off for an organization until its administrator
enables them in Einstellungen. In the retained local production configuration,
PostgreSQL stays on the internal `backend` network. Migration and bootstrap
services attach only there; the API additionally attaches to the external
`traefik` proxy network. Only the two workers that call the organization's provider, the
declaration worker and the invoice worker, additionally attach to
the project-local, non-internal `egress` network, without proxy attachment or a
published host port. Their explicit Docker gateway priorities are `backend: 0`
and `egress: 1`, keeping database traffic private and routing external traffic
through the egress gateway. The inbox worker stays on `backend` only.

That worker uses the fixed `https://api.openai.com/v1` SDK origin. The extraction
harness has no URL, browser or tool capability: provider calls use structured
outputs. The optional
`python -m app.workers.declaration_provider_smoke --organization-id <uuid>`
command requires that option (without it the command prints a message and exits
2). Run in the worker environment, it reads that organization's stored provider,
key, base URL and model through the worker database role and checks that the
model appears in the provider's model list. The organization needs import
enabled, a key and a model; otherwise the command exits 1. It consumes no jobs
and sends no prompt, PDF, document content or Responses API request. The key is
never printed. This probe is not part of the portable installer or hosted deploy
workflow.

Docker's non-internal network is **not** a domain firewall. The fixed client
origin and tool-free harness prevent application-configured alternate destinations;
host/network policy must add an egress allowlist when a strict network-level
provider restriction is required.

### Database role separation

| Connection | Runtime role / setting | Boundary |
| --- | --- | --- |
| Ordinary web API | `app_rw` / `HV_DATABASE_URL` | No worker credential; no migrator connection |
| Declaration and invoice workers | `app_worker` / `HV_DATABASE_URL_WORKER` | No web URL fallback; no review credential |
| Dedicated human-review commands in API | `app_review` / `HV_DATABASE_URL_REVIEW` | Separate pool, no ordinary-role fallback |
| One-shot migration/bootstrap | Privileged ops credentials only | Never injected into app/worker runtime |

## Worker role prerequisite for migration 0070

Provision the separate `app_worker` login before upgrading an existing database.
Fresh volumes use the reviewed `infra/db/prod-init.sh`; existing volumes do not
rerun initialization automatically. Use that idempotent role provisioning script
with the protected `APP_WORKER_PASSWORD` supplied only to the database service.
Do not reset a populated volume, copy web credentials, or grant `app_worker` to
`app_rw`. Migration refuses a missing/privileged worker role or reverse membership.
This procedure requires the separately authorized deployment window.

The worker receives only `HV_DATABASE_URL_WORKER` for its runtime connection and
verifies that the current role is `app_worker`, without superuser, BYPASSRLS or
CREATEROLE. The web service continues with `app_rw` and receives no worker URL.
A missing worker URL fails startup; there is no fallback. Both roles remain subject
to tenant/source RLS. Only the worker can claim, renew and transition extraction
leases. After migration, retain this role separation during rollback and pause
workers before credential rotation. Source enforcement itself remains disabled.

## Isolated review runtime (0073)

Provision the independent `app_review` login before migration 0073 on an existing
volume, using the protected `APP_REVIEW_PASSWORD` and the reviewed `prod-init.sh`
procedure in a separately authorized maintenance operation. Do not reset volumes
or grant app_rw/app_worker membership. The review role is NOINHERIT, owns no objects,
has no elevated flags, parent roles or delegates, and receives only explicit graph
SELECT privileges and narrow review commands from the migration. Startup of a new
volume includes it automatically. Existing database-service environment changes
must be accounted for in the maintenance procedure; editing a dotenv file alone
does not update an existing database container.

Only the API receives `HV_DATABASE_URL_REVIEW`; the extraction worker must never
receive it. The two mutation endpoints use a separate pool with no fallback to
HV_DATABASE_URL. Missing/unsafe review configuration returns REVIEW_RUNTIME_UNAVAILABLE.
Read-only review views keep their ordinary connection. Local development uses the
same dedicated setting, pointed at the dev-only app_review login from init.sql.

The runtime checks actual session/current role, no membership edges, no elevated
attributes or ownership, and no public-schema CREATE privilege. The retained
read-only runtime check also validates the review connection. This separation protects
against arbitrary ordinary-runtime SQL; it does not protect against compromise of
the API process or its dedicated review credential. Keep that credential server-side
and rotate it independently. Source activation remains disabled by this release.


## Organization erasure and retained-record access

The product flow is documented in
[organization export/import](docs/operations/organization-export.md#organization-erasure).
Migration **0147** stores the request, seven-day deadline, status and retention
list. Runtime database triggers also enforce read-only cooling-off for background
writers; the operator connection is the deliberate maintenance boundary.

Run due deletions from the matching release using the operator-owned migrator
credential store/environment and the same private document root as the instance:

```sh
python -m app.organization_deletion organization-deletion-run
```

This is an operator command, never a web route or a runtime-role privilege. It
processes due organizations one transaction at a time, verifies retained content,
records retained keys/bases/deadlines/hashes, deactivates every account and cleans
unretained files/exports after commit. Re-running also retries file cleanup for
completed organizations. A filesystem failure after commit requires that retry;
accounts remain blocked. Do not run it against a different document root.
One organization's failure is logged and does not stop later organizations. A
failed database transaction leaves that organization due in `cooling_off`; run
the same command again after resolving the cause. Until erasure actually commits,
its owner-admin can also cancel through the existing product action, including
after the seven-day deadline. The deadline is the earliest execution time.

After deletion the former owner has **no** login or read-only access. Retained
records are available only through operator maintenance with the migrator
connection. For an authorized retention request, use a read-only transaction,
first inspect the exact organization's `organization_deletion.retention`, then
select only the recorded keys from the named entity tables. The list also records
original storage URIs through the retained document metadata. Read those originals
through the configured storage backend and check their recorded SHA-256. Keep the
retrieval private and record the operator access in the operator's access log.
Never reactivate a former account or expose a retained-data HTTP route. Never
remove rows/files merely because a deadline has passed: ADR-0012 requires a
separate deliberate expiry/purge decision, and existing immutability guards remain.

The application does not choose an operator identity or invent an automatic purge
policy. Hosted operators must identify themselves in their privacy information,
protect retained records and backup copies, honor the published erasure/retention
process, and schedule the command using their existing operations mechanism.


## Organization AI settings (0178–0180)

Hosted and self-hosted organizations bring their own provider key. An `OWNER_ADMIN`
opens **Einstellungen → KI für Ihre Organisation**, selects the provider and, for a
compatible API, its „Adresse des Anbieters“ (0179), enters the key, loads that provider's model list,
chooses the models and enables import and/or property questions. Existing 0178
settings retain their OpenAI destination when upgraded. The
extraction model handles extraction, escalation and Q&A; since 0196 a second model
reads documents (see below). Every provider-listed model is
selectable; a provider may reject a model that lacks required capabilities. A
rejected key or unavailable list produces a German error. There is currently no
verified model-promotion evidence in this release, so no model is marked „geprüft“;
`core/ai_models.py:EVALUATED_MODELS` changes only with actual evaluation evidence.

**Upgrade action:** the removed `HV_OPENAI_API_KEY`, primary/escalation/Q&A model,
reasoning-effort and price environment keys are no longer read. Their values are
not migrated from the process environment. After upgrading, each organization
administrator must enter its own key and select its model in the page. AI remains
off until configured; no restart or `.env` change is needed after saving.

Keys are encrypted with a tenant-separated key derived from the existing
`SESSION_SECRET` (`HV_SESSION_SECRET` in containers). Web and declaration-worker
containers receive the same secret. Preserve it with the private deployment
configuration and database backup. Changing it makes previously stored AI keys
unreadable; administrators can replace or remove them on the page. The same change also
signs everyone out and breaks every enrolled second factor, see
[Rotating the session secret](#rotating-the-session-secret). Read responses
contain only key presence. Every save that sets, replaces or removes the key or
changes the import or Q&A switch appends an `ai_settings.updated` audit event
(`entity_type=organization_ai_settings`, actor: the administrator) whose payload
records only `set`/`replaced`/`removed` and the switch from/to values, never the
key. Product organization archives exclude AI runtime
configuration and credentials; destination organizations configure their own key.
Organization erasure deletes this mutable settings record.

The optional monthly USD limit combines imports and Q&A for one organization and
one UTC calendar month. Admission serializes reservations and counts known-price running imports
at their conservative per-import cap; unfinished Q&A retains its reserved charge.
Known model prices are provider-scoped documented constants in `core/ai_models.py`.
OpenAI uses `service_tier=default` and its existing long-context guard. Every
transport disables hidden retries.
The page explicitly says that unknown-price models are **not** constrained by this
monetary limit. Existing token, timeout, concurrency, source review and per-run
bounds still apply. Changing settings affects the next request/job; an admitted
in-flight call finishes and accounts against its original reservation.

The portable `declaration-worker` starts and stops with the app, including update
and restore maintenance windows and the managed hosted release path of
`scripts/deploy-server.sh`. It joins internal `backend` for PostgreSQL and a
separate non-internal `egress` network for the configured provider; it publishes no
ports. The web process also contacts the selected provider for model discovery and
Q&A. Operator egress rules must permit the selected origin, including the explicit
local service in a self-hosted deployment. Hosted custom endpoints retain the
public-HTTPS restriction described below.


### Provider selection and request timeout (0179–0180)

The organization AI card supports OpenAI, an OpenAI-compatible API with an explicit
„Adresse des Anbieters“ (including `/v1` where required), and the implemented Anthropic Messages
adapter. Each organization supplies its own key and selects a provider-listed model.
A local service without authentication still needs a placeholder key value in the
form. No environment key or alternative provider is used when the selected provider
fails. Model listing does not certify structured output or vision support.

Self-hosting allows trusted local HTTP endpoints. Hosted custom endpoints require
public HTTPS; DNS/IP validation, connection pinning, disabled redirects and disabled
environment proxies protect the request destination. Changing destination requires
a fresh key. Unknown model prices are shown as unknown and monetary limits are not
enforced for them; token, attempt and timeout limits still apply. Provider retention
is contractual; choosing an endpoint does not activate ZDR. See
[ADR 0014](docs/adr/0014-provider-neutral-ai-runtime.md) for the decision, boundaries
and evaluation boundaries. Model quality, visual-input support and remaining live
acceptance are tracked separately in [#399](https://github.com/itskeKs/verwalino/issues/399).

Administrators can save an optional **Zeitlimit pro Anfrage** for the selected
provider endpoint. The database stores whole seconds from 1 to 3600. An empty value
uses 180 seconds for compatible APIs. For OpenAI and Anthropic, declaration imports,
invoices and inbox extraction default to 600 seconds per request
(`HV_DECLARATION_PROVIDER_TIMEOUT_SECONDS`). An environment file copied from an older
`.env.example` still sets that key to 60 and keeps 60 after the upgrade: remove the line
or raise it. Property Q&A defaults to 30 seconds. Explicit
values apply to extraction and property Q&A from the next request, without a
container restart or operator environment change. Changing provider or API address
resets the form to the new endpoint's default. This timeout bounds one request;
existing per-run token/attempt caps and the independent worker heartbeat remain.
For property questions, the endpoint timeout is an upper bound. The application
also reads the actual stored budget-reservation expiry (including strict reviewed
policy), reserves ten seconds for final accounting, and bounds the entire provider
wait by the earlier deadline. Setup and transaction time consume that lifetime.
A timed-out question retains its conservative cost before another question can
reclaim expired hourly capacity. Extraction keeps its compatible 180-second default.
The supported endpoint must still complete representative requests within the chosen
timeout; model quality and timing acceptance are separate from configuration.

Import and review screens distinguish provider-reported tokens from conservative
accounted totals and reservation-only or unknown usage. Partial provider reports
remain visible separately; failed or active runs never turn reservation ceilings
into observed consumption. Elapsed seconds remain available for every run. Cost estimates use that run's provider/model provenance. Unpriced runs
show **kein Preis bekannt**, even when settings later change to a priced model;
a numeric ledger placeholder is never displayed as free usage.

Migration 0179 preserves existing encrypted settings and adds the optional compatible
endpoint and provider constraint. Downgrade refuses configured non-OpenAI destinations
rather than silently losing their configuration. Existing rows keep their OpenAI
origin and credentials. 0180 is an accepted source for upgrades to 0256 alongside the
previous sources; production moves only through a reviewed release.

### Document reading and extraction models (0196)

An organization chooses two models of its one provider: **Dokumente einlesen**
(`document_model`, reads the pages of a document) and **Informationen extrahieren**
(`model`, extraction, assignments, rechecks and property questions). Both come from the
same provider model list and use the same endpoint, request timeout and key; the same
model may serve both roles, and saving one choice keeps the other. The settings read
model reports the price status of each (`price_known`, `document_price_known`); the
monthly limit is not enforced for an unpriced model. Changing provider or API address
clears both choices. Neither model change is part of the `ai_settings.updated` audit
diff. See [ADR 0017](docs/adr/0017-model-document-reading-replaces-tesseract.md).

**Upgrade action:** 0196 leaves `model` as it was and sets no reading model for any
organization. None is chosen automatically, also not the extraction model, and no
default or price list picks one. The declaration import needs both models: until an
administrator chooses „Dokumente einlesen“, creating a draft, uploading a document and
starting or retrying an import answer 503 `DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING`
(the import screen says that the administration has to choose a reading model), the
worker leaves queued imports untouched, and the settings card names what is missing.
An organization without switch, key or extraction model keeps
`DECLARATION_IMPORT_DISABLED`. Uploaded originals and their listing stay available;
property questions need only the extraction model. No restart or `.env` change is needed.

**What the declaration worker needs.** Reading a scan is a model request of the existing
`declaration-worker`, in the same process, with the same egress to the organization's provider
and the same memory and CPU limits: no new service, port or volume. The worker renders one page at
a time with Poppler (`pdftoppm`) and checks PDFs with qpdf; **it no longer needs Tesseract or the
German language pack**, and its healthcheck (`python -m app.workers.declaration_import
--healthcheck`) no longer asks for them (it checks qpdf, `pdftoppm`, the database role and the
document storage). The invoice worker no longer needs it either (#500). The inbox worker reads with a model too since 0198 (#501), and the image no longer contains
Tesseract ([#502](#tesseract-is-removed-issue-502)). The reading model must accept image input: otherwise
the job ends with `PROVIDER_IMAGE_INPUT_UNSUPPORTED` and the import screen says so in German;
the original is kept and nothing is applied. Reading and extraction are both metered and count
together against the per-import limits (`HV_DECLARATION_MAX_*`; they default to 2,500,000 input tokens,
500,000 output tokens and 3.00 USD, sized for the 200 scanned A4 pages the page limit permits) and the
organization's monthly limit. The `HV_DECLARATION_OCR_*` keys keep their names and now bound the page
rendering (800,000,000 pixels per import; the temporary bound of 256 MiB applies to one page render). The
upload limit of 25 MiB per PDF (`HV_DECLARATION_MAX_PDF_BYTES`) bounds a large scan first: a scan of 200
pages in high resolution can exceed it before the page limit is reached.

**Version defaults.** The extraction prompt version is `declaration-v6`, the schema version `4` and the harness version
`9` (compatible endpoints `10`, Anthropic fingerprint `v8`); the reading prompt is `reading-v1`
with schema `reading-1`; the invoice extraction prompt is `invoice-v2` with schema `invoice-2` (ten fields, the vendor's IBAN among them, and for every stated value the page and passage it was found on; shared by the inbox, #501), and a proposal
that the models made carries the processor version `invoice-model-v1` (the inbox's `intake-model-v1`; the deterministic parsers keep
`invoice-local-v1` and `intake-local-v1`). The reading and invoice versions are constants, not settings. `docker-compose.prod.yml` and `.env.example` carry the new defaults.
A protected env file that still pins `HV_DECLARATION_PROMPT_VERSION=declaration-v3`, `declaration-v4` or `declaration-v5`,
`HV_DECLARATION_SCHEMA_VERSION=2` or `3`, or `HV_DECLARATION_HARNESS_VERSION=3`, `4`, `5`, `6`, `7` or `8` keeps recording the old labels
on new runs: remove the pins when upgrading.

### Tesseract is removed (issue #502)

**Nothing to install, nothing to configure, no migration.** The runtime image no longer contains Tesseract, its German
language data or the Python binding (`pytesseract`), and no worker, import path or installer asks for them: the declaration
import (#499), the invoice worker (#500) and the inbox (#501) read a document through the organization's two models, so no path
needs a local text recognition any more. A host that ran Tesseract only for this application can drop it. Upgrading
changes no `.env` key (the `HV_DECLARATION_OCR_*` keys keep their names and bound the page rendering) and no data.

- **Scans, PNG and JPEG** are read only by the organization's models, and only after its AI import switch, key, both models and the
  provider confirmation that names the kind of document (see the sections above). Without that opt-in the original is kept and the
  document or attempt shows the structured reason; there is no local fallback and nothing leaves the host.
- **Structured e-invoices** (XRechnung, ZUGFeRD/Factur-X) are still parsed locally without a provider call.
- **PDF tools stay.** The image keeps Poppler (`pdftoppm`) and qpdf; pages are rendered and PDFs checked with them in bounded child
  processes, and the worker health checks require `pdftoppm` (and qpdf for the declaration worker), not Tesseract. The backend
  dependencies `pdf2image` and `pikepdf` that the rendering and the structural checks import are ordinary dependencies now: the
  `ocr` extra no longer exists, and a developer installs `uv sync --extra dev --extra ops`.
- **History is not rewritten.** A result stored by an earlier release may say that Tesseract read the text (processor versions
  `invoice-local-v1` and `intake-local-v1`, reasons such as `ocr_unavailable`); it keeps its record and its German explanation.
