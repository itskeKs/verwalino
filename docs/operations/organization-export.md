# Organization export

Organization exports are portable product data, separate from the paired
PostgreSQL dump and document backup described in [DEPLOY.md](../../DEPLOY.md).
They contain personal data and originals. Store and transfer them privately.

## Delivery boundary

Owner-administrators can export, import into an empty organization, and request
organization erasure. From “Einstellungen”, “Organisationsdaten exportieren”
leads to “Organisationsdaten” on “Benutzer”. Both export actions announce
preparation and handoff to the browser download. A successful import clears the
selected archive, shows a completion block, and disables another import for the
rest of that visit. The server checks that the target is empty on every import.

**What the admin may see is what is exported.** Export
uses administrator RLS and column privileges; there is no full-transfer definer.
Missing private provenance can therefore make an archive non-importable. The
importer refuses missing dependencies with a German explanation and a collapsed
technical detail block containing entity, source IDs and count;
it never silently drops them or borrows another organization's rows.
Every hashed `entities/` file must appear in `entity_order`; an unlisted entity
file is refused with 422 before restoration, rather than silently skipped.

The same-database round trip uses synthetic organizations A and B. The maintainer
must still rehearse a real export into a fresh self-host installation; the local
checks do not start that stack or replace installation acceptance.

## API and lifetime

`POST /api/organizations/export` returns a gzip-compressed tar archive directly.
`X-Export-ID` identifies it; `GET /api/organizations/export/{id}` downloads the
same artifact. Both routes require the live `OWNER_ADMIN` role and derive the
organization exclusively from the authenticated session. Foreign and unknown
export IDs both return 404. Responses use private, no-store caching and an
attachment disposition. No public URL or bearer download token is issued.

Both responses also say whether the import of this installation can restore the
archive: `X-Export-Importable` is `true` or `false`, and when it is `false`,
`X-Export-Exceeded` lists each limit of the capacity table the archive exceeds as
JSON, `[{"name": "archive_bytes", "figure": 37748736, "limit": 26214400}]` (names,
figures and limits: "Import capacity" below). The archive is delivered either way.
The download measures the stored archive again, so it states what the table says
now. The Users page shows the statement under „Daten exportieren“ and, after
„Jetzt frischen Export erstellen“, in the deletion section; an archive the import
accepts shows nothing.

The audit event commits before an artifact is atomically published or bytes are
disclosed. Unpublished crash remnants also expire during cleanup.
One creation per organization per minute is allowed; simultaneous creation is
refused. Download checks current export visibility again and refuses a stale
artifact when previously exported values or permissions have changed. Request
a new export in that case. A replacement removes the previous artifact after
commit; a failed replacement preserves it. An open download can finish even
when a replacement removes its pathname.

Artifacts live under
`HV_DOCUMENT_STORAGE_ROOT/.organization-exports/<organization UUID>/<export UUID>.tar.gz`
with private directory/file permissions. This separate directory is not the
original-document store and does not consume duplicate original-document quota.
Artifacts expire after 24 hours; creation opportunistically removes expired
artifacts. Operators must also invoke `python -m app.organization_export cleanup`
regularly, including when no new exports are requested. The command opens no
database and never removes original documents. Audit events remain append-only.

While an export runs, its archive grows in `<export UUID>.pending` in the same
directory; the audit commit renames it to `.tar.gz`, and a failed export removes
it. A process that is killed during the build (out of memory, a deploy's SIGKILL,
a power cut) cannot, so a partial `.pending` can stay behind. It holds exported
organization data, including personal data, in the same private permissions as a
published artifact, and it is never served: only `<export UUID>.tar.gz` is
downloadable. The 24-hour sweep removes it like an expired artifact, once its last
write is more than 24 hours old: when any export starts (creation sweeps the
directories of all organizations) or when the operator runs
`python -m app.organization_export cleanup`; the erasure of its organization
removes it as well. Until one of these runs it stays in the document store. To
remove it at once, in the app container and while no export is running (an
export in progress keeps writing its `.pending`):
`find "$HV_DOCUMENT_STORAGE_ROOT/.organization-exports" -name '*.pending' -mmin +15 -delete`.

An import extracts the uploaded archive into a private run directory
`HV_DOCUMENT_STORAGE_ROOT/.organization-imports/<organization UUID>/<run UUID>/`
(directories of mode 0700 beside the export artifacts), never into the container's
temporary directory, and removes it after every outcome: success, refusal, an
exception and a cancelled request; the organization's directory goes with its last
run. A process that is killed during an import leaves its run directory behind. It
holds extracted organization data, including personal data, and no process owns it.
The same 24-hour sweep removes a run directory whose last change is more than 24
hours old, and `python -m app.organization_export cleanup` prints the expired exports
and import remnants it removed together. The erasure of an organization removes
its run directories at once, whatever their age; a link in the import storage
(the root, the organization's directory or a member) makes the erasure refuse
instead of following it, as for the export artifacts. Each running import needs up
to `expanded_bytes` of free space in the document store (see the capacity table
below) until it ends. Both backups archive the whole document store without an
exclusion, so a remnant present at backup time is in the backup.

## Version-two format (version one remains importable)

The archive contains only regular files. It preserves no host paths, filesystem
owners or source permissions. All metadata is UTF-8.

| Member | Contract |
| --- | --- |
| `manifest.json` | `format: verwalino-organization-export`, integer `version: 2`, creation timestamp, application version, release schema head, source organization ID/name, `entity_order`, `row_counts`, member `sha256` map, document-to-entity mapping and visibility exclusions |
| `entities/<entity>.jsonl` | One JSON object per row, newline terminated; an empty visible entity has an empty file |
| `documents/<document UUID>` | Verified original bytes, without filename or host-path dependencies; the manifest maps the UUID to its entity |
| `csv/payment.csv`, `csv/cost_entry.csv` | Companions from the existing CSV renderers, retaining their German headers, exact amounts, UTF-8 BOM and spreadsheet-injection protection |
| `README.md` | Embedded format and visibility explanation |

SHA-256 covers every member except `manifest.json`, which cannot hash itself.
It is an integrity check, not proof that an archive was issued by a trusted party.
Document content and recorded size/hash must agree before an archive is published.
A missing or corrupt original refuses the whole export; no partial artifact is
published. Rows with a UUID primary key carry `source_id`: the original identity survives
repeated transfers even when `id` changes. Rows with composite natural keys keep
those constituent keys; no synthetic primary key is invented. Version-one rows
use `id` as their source identity. UUIDs remain strings. Top-level numeric database columns are exact
strings, dates/timestamps are ISO 8601, and booleans/null retain their JSON types.
Numbers embedded in JSON snapshots retain their numeric type and precision.

The stable product order is organization, management mandates, properties, units,
persons, tenant/owner/vendor profiles, leases/rent history, ownership, global cost
categories, costs, bank accounts/transactions, payments, settlement runs/lines,
economic plans/lines, special levies/allocations, dunning, meters/readings, letter
templates/documents, invoice/attachment/property/mandate/intake originals, document
references, users, memberships and audit events. Additional visible provenance
entities follow alphabetically. The manifest gives the authoritative order and
counts for this archive. The file order is not a promise that raw database inserts
in that order are sufficient: users, cyclic references and generated provenance
need an import adapter. Global categories retain their stable `code` and
`plan_version`; the importer resolves these against its seeded catalog.

## Visibility, credentials and limits

The data snapshot is one SQL statement as the ordinary administrator connection,
with transaction-local organization/user context, SELECT RLS and column grants.
Existing source export capabilities apply in addition to read visibility.
Foreign-key dependents are omitted when their required parent is not exported;
this also prevents readable child text from circumventing a parent's export
restriction. Audit subjects and the source identities in import/dunning receipts
must also survive filtering. A CSV import batch is the one receipt that is cut
instead: it keeps the rows of the records the archive holds, without their CSV
line numbers (whose gaps would count the others), and its counts are recounted
from those rows, so a record outside the export grant shows neither its identity,
nor its key, nor its count; a batch none of whose records is exported is left out. Audit events without an exported typed subject are
omitted. Prepared mail originals are included only with their export-authorized
document and original recipient. Recount-only paths do not grant file access.
No privileged data connection or definer aggregation exports rows.

The manifest lists inaccessible entities and excluded column names. It never
reports hidden row IDs or hidden counts. Password hashes, authentication/reset
tokens, worker lease tokens and session generations are excluded, including
credential fields in structured audit payloads. Global authentication/setup/signup
and throttle tables are outside the export. So are the organization's AI settings (the key and
the two model choices, „Dokumente einlesen“ and „Informationen extrahieren“), the metering
ledger of the model-assisted invoice path (`invoice_model_call`, 0197: one row per model request of an
unstructured invoice; it holds the usage that the invoice screen shows as „Verbrauch der KI-Verarbeitung“;
the export inventory leaves it out and the retention catalog classifies it `delete`, so it is removed when
the organization is erased) and the page
transcripts of declaration imports (`declaration_page_reading`): the transcripts are working data
copied from originals that the archive does contain. They are kept as long as the import's documents
(until the organization is erased) and are not exported, so after a restore the evidence re-check of a
scanned import in the recorded evaluation is `UNAVAILABLE`, and after an import an administrator
chooses the models again. The same holds for the invoice ledger: after a restore an invoice shows no
usage and its earlier requests no longer count towards the monthly total. The model names of finished runs stay with the run
(`declaration_extraction_run.model_name`, `document_model_name`). Special levy allocation rows that a later change of
ownership superseded are exported with their markers (`special_levy_allocation_supersession`), and an
import restores both, so owner accounts, dunning and the settlement count the same rows after a
restore: only rows without a marker count. The audit entry `special_levy.allocation_moved` is exported
as well. Original files are copied unchanged;
their uploaded content can itself contain sensitive information.

Metadata rows are currently buffered in memory. The archive is written straight
into its unpublished artifact (`<export UUID>.pending` in the export directory
above), never into the container's temporary directory: the hosted `/tmp` is a
128 MiB tmpfs, and an organization with about 310 MB of originals failed every
export there (#1107). Each original is checked against its checksum through a
copy that stays in memory up to 8 MiB and spills beyond that into an unnamed
file in the same export directory. An export therefore holds at most one 8 MiB
copy in memory besides the metadata rows, writes nothing to `/tmp`, and needs
room in the document store for two archives plus its largest original at the
peak: the previous export, if one from the last 24 hours exists, is removed only
after the new one is committed.
Downloads stream in 64 KiB chunks. A creation that fails anyway answers 500 with
„Der Export konnte nicht erstellt werden. Bitte versuchen Sie es später erneut.
Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den
Betreiber.“ and the request ID; the log line `Organization export failed` under
that ID keeps the cause. Large asynchronous export jobs remain pending; do not infer
that the current direct-download path has been validated for arbitrarily large
self-host databases. The current storage backend is local filesystem only.

Organization deletion must remove these transient exports as well as reconcile
personal data under [ADR-0012](../adr/0012-gdpr-erasure-vs-gobd-retention.md).
Retained originals, frozen financial records, audit/provenance and their required
dependencies cannot be erased or rewritten to make an import/deletion test pass.

## Import and refusal rules

`POST /api/organizations/import` accepts multipart field `file` and requires the
live `OWNER_ADMIN` role. `/api/organizations/me` reports `import_available` for
administrators and the current deletion state for members. The admission check
counts every domain table, including rows hidden by source RLS: any domain row
returns **409** „Daten können nur in eine leere Organisation importiert werden.“.
Existing users, memberships and audit events alone do not make a new
organization non-empty, and neither do the settings an administrator may save
before importing (revision 0236, #416): the Mahneinstellungen
(`dunning_settings`) and the organization's AI settings
(`organization_ai_settings`). An archived dunning policy replaces one saved
before the import, in the import's transaction, so a refused import leaves the
saved policy as it was; an archive without a dunning policy (the source never
saved one) leaves the saved policy unchanged. AI settings are never exported, so
an import leaves the stored key and the model choices as they are. A property or
any other record beside saved settings still returns 409. The admission function
reveals only this boolean and collisions of administrator-supplied UUIDs, never
foreign row contents.

The import result and its `organization.import.completed` audit event share the
same `row_counts`. The summary in the data import card adds these counts.
Each restored archive record counts once, including the updated organization,
creation receipts, CSV import batches and verified document references created
by database triggers. Reused users, reused memberships, seeded cost categories
and skipped evidence add zero. Linking a reversal to its original adds no
extra count, and the new completion event itself is outside the tally. The
archive manifest and admission limits still count incoming archive records.

Legal document assents (`legal_document_assent`: terms and AV-Vertrag version,
time and administrator recorded at hosted sign-up) are exported with the
organization. Each row in `entities/legal_document_assent.jsonl` includes a
descriptive German `document_label` alongside the stored document code.
`TERMS` carries “Nutzungsbedingungen” and `AV` carries
“Auftragsverarbeitungsvertrag”. The original identifiers, version and assent
time are preserved. The importer accepts earlier assent rows without the label
and permits the additional field only on assent rows.

Assents are never imported: an assent is evidence this installation
collected from its own sign-up, and an archive — however well hashed — must not
be able to plant or rewrite it. An archive containing
`entities/legal_document_assent.jsonl` therefore still imports with 200 and the
rest of the organization restores as usual, while the archived assent rows are
skipped; an organization that signed up on the hosted service keeps exactly its
own sign-up assent records when it later imports an archive. The table stays
writable only by the sign-up provisioning trigger.

AI provider confirmations (`organization_ai_confirmation`: confirmer, time,
text version and the provider or base-URL destination recorded when an
administrator stores or replaces the organization's own AI key) follow the same
rule. They are part of the export for the customer's own portability, but an
archive containing `entities/organization_ai_confirmation.jsonl` imports with
200 while its rows are skipped: a confirmation is evidence this installation
collected, and an archive must not be able to plant or rewrite it. The table
carries no key material and is erased with the organization.

**Creation receipts and CSV import batches.** Property creation receipts
(`property_creation_receipt`) and the batches of the CSV master-data import
(`master_import_batch`) are restored with their archived actor (#750). The
property form always sends an `Idempotency-Key`, and the server keeps a receipt
of it (organization, acting user, key, request digest, property); the CSV import
keeps one batch per applied import (its result names every property, unit and
person it created) and one receipt per property it created. A property, unit or
person that a receipt or a batch names is refused for deletion with 409 "Ein
unveränderlicher Nachweis, zum Beispiel über das Anlegen oder einen Import, hält
diesen Eintrag fest. Er kann deshalb nicht gelöscht werden.", in the source and,
since the receipts are restored, in the restored organization too. The actor of a
restored receipt or batch is the account the import maps the archived actor to:
the importing administrator's own account when the archived actor carried that
sign-in address (the source organization was deleted first), otherwise the
inactive placeholder of the archived actor, which cannot sign in. The importing
administrator is never recorded as the actor of a request they did not make.
Normally the insert policies `property_creation_insert` and `master_import_insert`
accept only rows whose actor is the signed-in user. For the one row an import is
restoring they accept another actor: the import names that row's actor and request
key (the two identify the row within the organization) in the transaction-local
setting `app.organization_import_property_creation_receipt` or
`app.organization_import_master_import_batch` around that one insert, and the
policy accepts it only for an inactive account of the same organization whose
password is the unusable `!` the import writes for an archived user, and only while
the signed-in user is an active administrator of the organization. The organization,
the role administrator or clerk and, for a creation receipt, the `prepare` right on
its property are still required, and both tables stay immutable
([ADR 0016](../adr/0016-import-names-the-restored-dunning-context-for-its-preparer.md)).
The property of a restored receipt and the identifiers in a restored batch's result
are the restored records; request digest and creation time are the archived ones.
A batch row carries a reference and a record key, and the restore treats them
differently. `id` is the reference: it follows its record to the restored record.
`key` is the CSV text the clerk typed, evidence of what was imported, and is
restored exactly as archived, even when it happens to spell an identifier the
import renews (the id of a record, a request key). The archive format is
unchanged and an archive written by an earlier version holds the keys as its
organization stored them, so it restores the same way; only a key that spells a
renewed identifier was rewritten by earlier versions of the import, and an
organization restored by such a version keeps, and exports, the rewritten key. The request key is renewed, as every
request identifier of an import, so a request
repeated with the old key in the restored organization is a new request; in a
source organization that still exists the same key answers as before (the same
property, or 409 for a changed request).

The archive carries the receipts and batches of every member, not only the
exporting administrator's: the source refuses the deletion whoever made the
receipt, so a property a clerk or another administrator created in the form, and
the records of a CSV import they ran, keep the refusal after a restore too, with
that member's placeholder as the actor. Every request, screen and route reads a
receipt or a batch of its own actor only (`property_creation_read`,
`master_import_read`). The export, and its download check, read them all: for its
one snapshot statement the export sets the transaction-local setting
`app.organization_export` to the organization, and each read policy has exactly
one more way in, `organization_export_reads(organization)`, which is true only
while that setting names this organization and the signed-in user is an active
administrator of it. A clerk, a reader, a deactivated administrator and a session
of another organization read the same with or without the setting; only
`organization_export_service.py` sets it, and a test fails when another file
under `backend/app` names it. Under strict source security a batch can name a
record the exporting administrator may not export; the batch is then carried
with the rows of the records the archive holds (see "Visibility, credentials and
limits"), and those keep their refusal. An archive written before this change
holds the exporting administrator's own receipts and batches only, and leaves out
a batch that names any record it does not hold; it restores what it holds the same
way, and an import before #750 skipped both files.

**What the import restores and what it leaves out.** Everything the manifest
lists in `entity_order` is restored in dependency order, except the two
entities above (`NOT_RESTORED_ENTITIES` in `organization_import_service.py`,
the one list the importer reads): legal assents and AI provider confirmations.
Accounts other than
the importing administrator are restored as inactive placeholders without
credentials; accounting scopes, scope bindings, scope grants and attachments
that name such an account are refused (see "Importing accounting scopes and
attachments" below).

The importer checks the format, safe regular-file members, exact manifest/member
hash coverage, row counts, organization identity, and the release's Alembic
ancestry. The same or an older known schema is accepted; newer/unknown heads are
**422**. For pre-0167 archives, a missing register `resolution_date` is copied
from the archived meeting only through a valid resolution/meeting/property relationship
within the exported organization. Missing or inconsistent sources refuse the whole
import. Existing date snapshots and all other archived register fields remain unchanged.
Archives from before migration 0253 (releases up to v0.6.0 among them) carry `design_theme`
on their `user` rows; the import ignores that field of the retired design choice. In an
archive of 0253 or newer it is an unknown column, which refuses the import.
Version 1 and 2 are accepted. Hashes provide integrity, not issuer
provenance. Gzip and PAX/GNU extension headers are refused before their
payload is read; official v1/v2 exports do not use them.

**Import capacity.** The limits of the import are one table, `TransferCapacity` in
`backend/app/core/transfer_capacity.py`, read by the importer (`read_archive`) and
by the export, with the deployment fact hosted or self-host (the one `get_quota_plan()`
reads) as its only branch; both branches return today's values as documented
constants, not configuration keys. A figure equal to its limit passes.

| Name | Limit today | What the importer counts |
|---|---|---|
| `archive_bytes` | 25 MiB, the existing upload limit (26 MiB raw multipart envelope) | the compressed archive |
| `expanded_bytes` | 512 MiB | every member's 512-byte header, its bytes and padding, and the zero tail after the end blocks |
| `metadata_bytes` | 32 MiB | the bytes of all members but the originals (entities, CSV companions, README, manifest) |
| `decoded_metadata_bytes` | 64 MiB | a conservative memory budget: `sys.getsizeof` summed over each decoded row |
| `document_bytes` | 64 MiB | one original (a `documents/` member) |
| `members` | 10,000 | regular members of the archive |
| `rows` | 20,000 | lines of all entity files |
| `row_bytes` | 2 MiB | one line of an entity file with its newline, and the manifest |

The export measures these figures while it writes (the size of the unpublished
artifact once the tar is closed, the members the tar holds, each line of an entity
file) and compares them with the table; the download reads the stored archive back
to the same figures. A test imports an exported archive at each stated figure and
one below it, so the export counts exactly what the importer counts, and a second
test fails when a module of the export or import path defines a limit of its own or
writes a size into a refusal text. Larger imports need a worker-based transfer
increment (#1295); until then an archive above any limit is refused by the import and
stated as such by the export, which still delivers it: it stays valid for an
installation with higher capacity.

Failed self-hosted imports remove only previously absent destination files,
before the database rollback releases exclusive import admission. Existing files
remain untouched. Deferred integrity checks run before the importer returns, so
their refusals use the same protected cleanup path. Hosted imports retain the
storage layer's transaction and filesystem locking. Ordinary unlimited storage
operations do not acquire hosted quota locks or change their cleanup behavior.
Originals move from the run directory into the store; whatever a failed import
left in its run directory goes with it, and a failure removes the moved originals
that were absent before, as above.

**Memory and time of an import.** The importer keeps the decoded metadata rows in
memory, within the limits above, and never more than 64 KiB of an original: each
member is written to the run directory in 64 KiB chunks while its SHA-256 is
computed, and each original then moves into the store by rename after a streamed
check of that SHA-256 (`put_document_from_path`, with the upload cap, the hosted
quota lock and the storage admission of an upload). Two rows with the same bytes
share one stored object. The insertion order is computed once from each row's
dependencies (`insertion_order`), in time that grows with the rows and their
dependencies, not with their square; it is the order of the former pass loop: pass
by pass, within a pass by archive position. Measured on a synthetic archive at
today's limits (19,979 rows, 19 originals of 25 MiB, 475 MiB expanded): the
import's peak traced Python allocation was 53.5 MiB (74.2 MiB before #1333, which
held one whole original), and its 80 to 90 seconds are the database's, one insert
per row. Ordering 20,000 rows listed child first takes less than 0.1 seconds; the
former loop needed 3.7 seconds for 4,000 such rows and four times as long for twice
as many.

Every UUID collision is consistently remapped. Collision-free entity IDs are
preserved (including on a fresh installation). The organization always maps to
the destination. Global cost categories resolve by `code` and `plan_version`.
References, including UUIDs in structured snapshots, follow the same map.
Frozen snapshot hashes are verified against the source payload and recomputed
for the newly mapped payload before insertion; source originals remain exact bytes.
Imported source identities are recorded in the immutable import audit receipt
and re-exported as `source_id`; imported historical receipts do not override the
new local receipt. The latest local completion receipt takes precedence. Request identifiers are regenerated consistently. The target organization keeps its ID; its descriptive row is restored from the
archive. Its existing administrator account is kept. Users match normalized
email addresses within the destination only. An archive that names the sign-in
address of another account of the destination, active or not (a colleague of the
importing administrator, whose own address is the one exception), is refused with
**422**, code `IMPORT_USER_ADDRESS_HELD`, entity `user`, the archived IDs of those users
and their count. The German sentence names the first address in alphabetical order and
how many more there are, and says that the import would lock that account and that
nothing was changed. Nothing is written: the colleague keeps their password, their
status and their name and can still sign in (an import used to set such an account
inactive with the unusable password). Mapping an archived actor onto a living
colleague is not offered. Only accounts of the destination are compared, so an
address another organization holds never refuses an import, no account of another
organization is changed, and the answer does not tell whether another organization
holds an address (see below). The other users, whose address no account of the destination holds,
are inactive with an unusable password; an administrator must reset their password
and activate them before login. A sign-in address belongs to exactly one organization: an
archived user whose address a live account holds (usually the still-existing
source organization) gets the deterministic non-sign-in address
`<id>-<destination organization id>@imported.archive.invalid`, and the address
stays with its live owner. An address nobody holds is restored unchanged. A
different bootstrap mailbox remains an additional local account; round-trip
count comparisons use a matching bootstrap mailbox (a different one adds one
local user and membership row) and exclude the new local import audit receipt.
Contact creation records the importing administrator as the new
custodian, without claiming the historical author performed a local operation.

**Tasks.** A restored task keeps its title, note, due date, status and its links to
the property, unit and lease. Its creator and its assignee are the importing
administrator, not the archived accounts: the import is the actor of the insert,
`task_insert` binds the creator to the signed-in user, and the task guard takes
only an active member of the organization as assignee, which an archived account
is not after the import. This holds beside the living source organization and
after it was deleted, whoever created or was assigned the task. The original
creator and assignee are not recorded in the restored organization; they remain
in the archive file and in the source organization while it exists. The task list
shows the importing administrator as responsible until someone reassigns the task.
[ADR 0015](../adr/0015-import-writes-the-importer-into-actor-bound-columns.md)
states the rule and where it does not carry over to other entities.

**Generated columns.** The export lists every readable column, so a column the
database computes from the others is in the archive too (for example
`person_data_domain.label`, `Contact ` followed by the contact's id). The import
never writes one: the database refuses a statement that names a generated column,
so `inventory` in `organization_export_service.py` reads the generated columns of
every entity from the catalog (`pg_attribute.attgenerated`) and
`without_generated_columns` in `organization_import_service.py` leaves them out of
every restored row. The restored value follows the restored row: the archived one
when the contact's id is kept, otherwise computed from the new id. An archive that
carries a generated column, whatever its value, imports the same way.

**Importing accounting scopes and attachments: when it works and when it is refused.**
Scopes, scope bindings, scope grants and attachments keep the archived account
as creator, reviewer, grantor or uploader. The import runs as the importing
administrator and the database accepts the rows of scopes, scope grants and
attachments only when that archived account is the importing administrator's
own account (insert policies `scope_insert` and `attachment_insert` bind the
actor column to the session user). This is the same limit as on earlier
releases. A scope binding is the exception: its reviewer may be another
archived account (see "Who is the reviewer of a restored scope binding"
below). In practice:

- It works when the source organization is gone (deleted, or the archive is
  restored on another installation), the importing administrator signs in with
  the address of the archived administrator, and that administrator is the only
  account that created the scopes, reviewed the bindings, gave the grants and
  uploaded the attachments (a binding another account reviewed does not
  matter, see below). Deleting an
  organization rewrites all its account addresses to `<id>@deleted.invalid`,
  which frees that address, and the address match above maps the archived
  administrator to the importing administrator. Evidence keeps its original
  actors; the importing administrator receives no extra grant.
- It is refused when any of these rows names another archived account, even
  after the source organization is gone: a scope created, a scope grant given
  or an attachment uploaded by a second administrator or a clerk, or by an
  administrator whose address the importing administrator does not carry.
  Such an account is an inactive placeholder after the import, so its first row
  cannot be inserted.
- It is refused while the source organization still holds the archived
  administrator's address (the archive is imported beside the living
  original): that administrator then is such a placeholder too.
- It is refused when the archive holds two active statements of one lease and
  type whose periods overlap without identical bounds and that belong to
  different accounting scopes (entity `accounting_scope_binding`): the database
  refuses the second of their bindings as it refuses any new binding (0220). Two
  overlapping statements of one scope, or one scope and one unclassified
  statement, are restored in any row order.

When a database write is refused, the administrator sees "Ein Datensatz aus dem
Archiv konnte nicht geschrieben werden." or a message naming the operation,
with code `IMPORT_INTEGRITY_REFUSAL`. The details identify the archived record
when its key uses the standard hyphenated UUID spelling and identifies a single
row in the archive. A rejected dunning context insert names the archived notice
ID. A rejected property creation or CSV receipt names the archived request key
and includes the archived actor ID when several actors reused that request key.
A frozen statement recipient is identified by its
statement, unit, and owner IDs together. These details identify the attempted
write. If the final integrity check fails, the administrator sees "Die
abschließende Integritätsprüfung des Archivimports ist fehlgeschlagen." with the
same code. The final check, session setup, and completion event provide no
source ID or count. Database diagnostics stay private. A refusal rolls back the
rows and discards new files.

If the source was already erased and the archive
meets the scope rules above, restore into an empty organization using the
administrator's matching sign-in address. On self-hosted installations, the
operator provisions the empty target and administrator through the
[self-host setup](../../DEPLOY.md#portable-docker-first-installation); self-registration is
unavailable. Cloning an organization with its scopes beside the living original
is not supported (owner decision on issue #134).

**Who is the reviewer of a restored scope binding.** The archived reviewer stays
the reviewer. `accounting_scope_binding.reviewed_by` is the account the import
maps the archived reviewer to: the importing administrator's own account when the
archived reviewer carried that sign-in address, otherwise the inactive placeholder
account of the clerk or second administrator who reviewed it (it keeps the archived
name, has no credentials and cannot sign in). This covers a payment that a clerk
booked on a classified bank account (the database records the clerk as reviewer of
the payment's binding) and an account that a second administrator classified. The
importing administrator is never recorded as the reviewer of a classification they
did not review, and no new column records the original reviewer. Normally the insert
policy `scope_insert` binds the reviewer of a new binding to the signed-in user. For
the one row an import is restoring it accepts another reviewer: the import names
that binding and its archived reviewer in the transaction-local setting
`app.organization_import_scope_binding` around that one insert, and the policy
accepts it only for an inactive account of the same organization whose password is
the unusable `!` the import writes for an archived user (a colleague deactivated in
the user list keeps their password and is no placeholder), and only while the signed-in
user is an active administrator of the organization. The organization, the importing
administrator's live `prepare` grant on the scope (restored from the archive before the
binding) and the origin `REVIEWED` are still required, and a binding stays immutable
([ADR 0016](../adr/0016-import-names-the-restored-dunning-context-for-its-preparer.md)).

**Payments on a classified bank account.** A payment keeps the binding the archive
holds for it, and a payment that has none (booked before its account was classified)
gets none. The database binds every payment that is inserted while its bank account
has a binding (trigger `bind_new_payment_to_account`, with the importing administrator
as reviewer), so the import restores a bank account's binding only after every payment
on that account, whichever order the archive lists the rows in and however long a
payment waits for its own references: the account of the clerk who booked it, the
original that a Storno reverses, or a settlement run. A Storno is linked to its
original before either of them is bound, which the payment immutability trigger allows
once (setting `reversed_by_id`); amounts, directions, dates, booking users and the
reversal link equal the source. Two kinds of payment are still restored after the
account's binding, because the database needs it first: a released reserve draft
(its own binding comes first, and the trigger keeps it) and a payment of a bank
movement whose classified cost match waits for the account's binding. No trigger,
policy or grant is changed for this.

**Reserve ledger (#1506).** The import checks the restored ledger against the limits on live writes.
It retains amounts, components, dates, reasons, creation times, mapped
actors, links and individual counter-entries. A failed check rolls back the import with
`IMPORT_RESERVE_LEDGER_STATE` and the affected archive IDs.

A finalized Jahresabrechnung or Vermögensbericht names its own movements in its frozen ledger.
A standing statement must also list movements in the same period and Abrechnungskreis. A deleted
correction draft can explain a later movement, including one omitted from a Vermögensbericht that
copied the Jahresabrechnung. The check accounts for runs that belonged to separate scopes at the
time. Any finalized statement of the property can document a payment assignment or funding link.
Late cash for an earlier year must have been booked after finalization and before correction began.
Even a replaced statement that lists an original must list all its counter-entries.
An opening belongs only in the first ledger period and a deleted draft cannot excuse a missing opening.

Export with access to **all Abrechnungskreise of the property**. For each property and settlement
period, the import checks each original unit contribution against the most the period's
hand-assigned Hausgeld movements could leave for unit contributions. For each finalized statement
the net contributions listed in its frozen ledger must also fit that limit together.

The import counts each payment, refund and Storno separately, with its sign. For each finalized
plan covering the value date, including superseded plans, it takes the largest rounded share
given by any unit's reserve-to-annual-advance ratio and subtracts the signed assignment, with a
minimum of zero. Plan cells one cent apart can reflect a tie decided by IDs. The import allows
that cent to move in either direction and includes reserves of units without an advance in the
other units' maximum shares. Splitting the share and
assignment separately can move one further cent for every two units with positive possible reserves
after the first (none for one or two units). The largest result across covering plans counts.
A movement without a covering plan adds nothing.

The import does not reconstruct ownership. For example, with three units at the same ratio,
€2,600 of Hausgeld, a €1,200 reserve share and €100 already assigned, the limit is €1,100.01.
A later sale or a corrected ownership start can change the split across units.
A draft can retain earlier corrections and add new ones under the revised split. The import
preserves these entries even when their total exceeds €1,100.01. Finalization checks each unit
against its current share of booked Hausgeld and refuses unsupported contributions.
A counter-entry cannot exceed its original and the net must stay between zero and the original amount.

A withdrawal or adjustment stands or is cancelled in full. The archive does not prove what the funding
of a cost item was at the moment of each movement, so the import checks what holds in every order. A
draw is a withdrawal, a payout or a negative adjustment. For each cost item, together with the items
corrected into it:

- Every single draw, also one taken back or reversed, fits the gross amount of its item (zero for an
  unconfirmed item), on top of the standing draws on the items corrected into it less every positive
  adjustment ever recorded.
- If a draw on the item stands, all standing draws less every positive adjustment ever recorded fit the
  gross amount.
- Positive adjustments never exceed the draws recorded, and the final funding is not negative.

Without a cancelled positive adjustment, funding stays within the largest gross amount of the chain (for
merged items: their combined limits). A cancelled positive adjustment widens this by its amount, because
the live ledger can have used its room for a later draw. No reserve history that the live funding rules
of this release or of v0.6.0 accept is refused by this check. A hand-edited archive can use the same
width: invented adjustments with their counter-entries raise the funding the import accepts for a cost
item, while each single draw still has to fit its gross amount.

**Known limits.** The checks use totals and individual amounts. Some indivisible amounts may
require a different split to reach the same standing withdrawals, payouts and net funding.
The checks of statement membership compare recorded times. If a request stalls between its start and its
lock while an opposing request runs to its end, such an export can be refused; no amount is involved.

Every frozen ledger line carrying a ledger entry ID must have that entry in the archive, including
payment assignments on ordinary cash lines and negative late cash after a Storno. The import checks
this reference by ID within the property. In the other direction, the import matches a correction by ID,
component and amount, an assigned payment by ID, payment ID and amount, an assigned Storno by ID
and payment ID, and a funding link by payment ID alone. The ledger shows a Storno with the negated
reserve cash of its payment, whatever was assigned to the Storno by hand.
It does not compare reasons, dates, cost references, payment status or payment amounts against
snapshots, and a hand-edited archive can harm only the importing organization.

**The unit a payment names.** An owner payment carries `unit_id`, the unit it pays (#1124), in
`entities/payment.jsonl`; a payment that names none has `null`. The import restores the unit through its new id, after the unit
and before the payment (the composite key of the payment, so the unit must belong to the payment's property),
and a Storno must name the unit of the payment it reverses: an archived pair whose units differ is refused
with `IMPORT_PAYMENT_REVERSAL_CHAIN` and nothing is written.

The unit must also fit the payment, by the rule that creating, editing and booking a payment apply (#1154), read from the
archive before any row is inserted: the payment is an owner's (`HAUSGELD_VORSCHUSS`, `RUECKLAGENANTEIL`, `SONDERZAHLUNG` or a
`NACHZAHLUNG` that has an owner), the unit belongs to the payment's property, and the payer holds or held the unit at any time
(an archived ownership row of that owner and unit that is not corrected; no date decides, so a seller's ended row counts). A
payment of any status that names a unit, a Storno included, is checked; a payment that names none never is. An archive with a
payment that fails is refused with **422**, code `IMPORT_PAYMENT_UNIT_REFUSED`, entity `payment`, the source IDs of the
payments that share the first reason (the alphabetically first code of `payment_unit_not_allowed`,
`payment_unit_not_owned`, `payment_unit_wrong_property`) and the German sentence of that reason; nothing is written, also
not the payments that are sound. A unit that is not in the archive, or that belongs to another property than the payment, is
still reported first as a missing dependency (the composite key).

**Bank accounts: a Laufendes Konto needs an IBAN.** The bank account form refuses a Laufendes Konto (`LAUFEND`) without an
IBAN since #618, and the import applies the same rule to the `bank_account` rows of an archive (#980), by the same function
(`app.engine.bank_account_iban.iban_refusal`) that `POST /api/bank-accounts` calls, before any row is inserted. A `LAUFEND`
row whose `iban` is `null`, empty or only whitespace refuses the whole import with **422**, code
`IMPORT_BANK_ACCOUNT_IBAN_REQUIRED`, entity `bank_account`, the source IDs of those rows and a German sentence that names the
account by its label and says what the form says: „Das laufende Konto „Hauskonto“ im Archiv hat keine IBAN. Ein laufendes
Konto braucht eine IBAN. Der Import wurde nicht ausgeführt; es wurde nichts geändert.“ With several such accounts the sentence
names the first one by label and counts the others („… und 2 weitere laufende Konten im Archiv haben keine IBAN.“); nothing
is written, also not the sound accounts. A row is never rewritten to pass: the archive format has no other type to turn it
into. A `RUECKLAGE` or `KAUTION` account without an IBAN imports as it is, and so does one with a blank IBAN, as before. An
export of this application carries a refused row for a Laufendes Konto saved before the rule; one whose IBAN is emptied in
„Bankkonto bearbeiten“ no longer arises, because `PATCH /api/bank-accounts/{id}` applies the same rule (#1311) and refuses
it, but a Laufendes Konto emptied before that change is in the same case.
The administrator can add the IBAN in the source and export again, unless a payment, a bank transaction or a SEPA creditor
or mandate already uses the account: the database then refuses a changed IBAN („IBAN und BIC eines bereits
verwendeten Bankkontos können nicht geändert werden. Bitte legen Sie stattdessen ein neues Bankkonto an.“), and the
organization's archive stays refused.

**Contact data domains and their grants.** A contact's data domain
(`person_data_domain`) and a grant of it (`person_data_grant`) are evidence of an
administrator's act, and the archived actor stays the actor. The restored domain
records as `created_by` the account the import maps the archived creator to, and
the restored grant records as `granted_by` the account the import maps the archived
grantor to: the importing administrator's own account when that administrator carried
the archived account's sign-in address (the source organization was deleted first),
otherwise the inactive placeholder account of the second administrator (or any other
administrator) who made it. A placeholder keeps the archived name, has no credentials
and cannot sign in. The importing administrator is never recorded as the creator or
grantor of a domain or grant they did not make, and no new column records the original
actor. Normally the trigger `protect_person_data_setup` binds `created_by` of a new
domain and `granted_by` of a new grant to the signed-in user. For the one row an import
is restoring it accepts another actor: the import names that row and its archived actor
in the transaction-local setting `app.organization_import_person_data_domain` or
`app.organization_import_person_data_grant` around that one insert, and the trigger
accepts it only for an inactive account of the same organization whose password is the
unusable `!` the import writes for an archived user (a colleague deactivated in the user
list keeps their password and is no placeholder), and only while the signed-in user is
an active administrator of the organization. Every other rule of the trigger still
holds, and a domain and a grant stay immutable (a grant allows only its one-way
revocation) ([ADR 0016](../adr/0016-import-names-the-restored-dunning-context-for-its-preparer.md)).

A grant is restored as the archive has it: its grantee, rights, reason, expiry and
revocation unchanged, and the time it was made (`created_at`). The grantee is the
account the import maps the archived user to: the importing administrator's own account
when they carried the archived address, otherwise a new inactive placeholder
of the archived member (a clerk, a second administrator), who keeps the archived name and
address and has no credentials. An account of the organization that holds the archived
address and is not the importing administrator's is neither: the import refuses the
archive (`IMPORT_USER_ADDRESS_HELD`). Normally the trigger takes a new grant only for an active
member, only unrevoked, and stamps `created_at` with the clock. For the one grant an import
is restoring, the same setting (`app.organization_import_person_data_grant`, which now
names the grant, its grantor and its grantee for every grant) opens three conditions:
the grantee may be the placeholder the setting names (a colleague deactivated in the
user list who keeps their password is no placeholder and a direct insert of such a grant
is still refused, and so is one to an account of another organization; an import never
meets the first case, because it refuses an archive that names the address of such an
account), a revoked grant keeps `revoked_at` and `revoked_by`,
and the grant keeps its archived `created_at`, which is what lets a grant whose expiry
has passed restore (a grant must expire after it was created, and the restore used to
stamp it again). A new grant, written by an administrator, stays as strict as before,
and a restored grant stays immutable except for its one-way revocation.

What a restored grant means for access: the access function `has_person_data_capability`
is unchanged and asks for an active member with a live grant. A grant to a placeholder
therefore gives no access while the account stays deactivated: no session of it is
accepted and its password is the unusable `!`. The import reactivates nobody and sets no
password. An administrator can reactivate the account on the user page. That sets no
password either, but the account is then reachable by whoever holds its sign-in address:
the administrator's password reset gives it a password, and so does the self-service
reset ("Passwort vergessen?") where the installation can send mail (SMTP and a
link origin configured, as on the hosted service or a portable installation with SMTP, see
[Password recovery configuration](../../DEPLOY.md#password-recovery-configuration)). The
self-service reset finds an active account by its address, mails the link to that address
and lets the holder set a password without an administrator. While the account is
deactivated it finds nothing and sends nothing, and without mail it never issues a link,
so there the administrator's reset is the only way. A placeholder whose archived address
was taken carries the synthetic address described above, which no mailbox receives, so
only the administrator's reset reaches it. Reactivating a placeholder therefore gives the
account back, with the rights of its restored live grants, to the holder of the archived
address. Those rights are what `has_person_data_capability` answers: exactly the restored
live grants. What they change for what the account reads depends on the source-security
mode of the organization: in the default mode `PREPARATION` the contact policies already
admit every contact (`person_source_row_access`, migration 0069), with or without a
grant, as they did in the source, and the grants decide once the organization enforces
source security. A revoked grant gives no access, before or after a reactivation, and
neither does a grant whose expiry has passed. The importing administrator gains no
access to a contact through the grants of other users; as an administrator they see the
domains and the grant list, as they did in the source. Beside the living source
organization no archived address is the importing administrator's, so every archived
member, the first administrator too, is a placeholder there, and their grants restore
the same way.

What differs from the source in a restored domain and grant: the `label` (`Contact `
and the contact's id, which is a new id when the installation still holds the source's
contacts, see "Generated columns"; the pages show the contact's name instead), a domain's `created_at` (the restore stamps it
again) and the names the accounts carry in the importing organization. The trigger also
writes its own audit event (`person_data.domain_prepared`, `person_data.grant_prepared`)
for the restore insert, naming the importing administrator as the actor of that act and
the restored row as its entity; for a grant restored as revoked it is also a
`person_data.grant_prepared`, never a revocation. The archived events, which keep the
archived actors, are restored beside it.

**Dunning notices.** A scoped dunning notice is restored with its immutable
scope context (`dunning_scope_context`: scope, period, lease or plan, and for an
owner notice on a special levy the frozen levy IDs) and with the archived
principal, fee, interest and level. An issued notice stays issued and frozen: it
is not issued again, renumbered or deletable, and its archived
`dunning_notice.issued` event is restored as it was, without a new one. The
database accepts a context only before its notice, with its scope selected and
with the importing administrator's live `prepare` grant on that scope, and an
issued notice only with their `approve` grant (`protect_dunning_context`,
`authorize_dunning_write`). The importer therefore writes the grants of the scope
first, then each context with its scope selected, then its notice. No guard is
relaxed: the deferred `validate_dunning_context` check (the frozen levies must
carry an allocation for the notice's owner and lie in the period and scope) still
runs on the restored rows, so an archive whose context the allocations do not back
is refused. A notice the importing administrator holds no live grant for is refused.

A scoped notice is restored only with its context. The database reads a notice without a context
row as an unscoped legacy notice, and the importer inserts a notice before the bindings of its
property, so it cannot tell a notice that lost its context from a legacy one. The import therefore
checks the archive before it writes anything: a dunning notice without a `dunning_scope_context` row
is refused with **422**, code `IMPORT_DUNNING_CONTEXT_MISSING`, entity `dunning_notice` and the
archived IDs of the notices, when a property its tenant or owner concerns is classified, that is,
named by an `accounting_scope_binding` or a `special_levy` of the archive. The tenant concerns the
properties of its leases, payments and settlement runs; the owner those of its ownership entries,
payments, plan lines and levy shares (the sources `dunning_legacy_subject_clear` and
`property_has_classified_finance` look at). A consistent export always carries the context, because
the export leaves out a notice that is not readable, so only a manipulated archive is refused. An
unscoped notice no scope concerns, draft or issued, is restored as it is.

**Who is the preparer of a restored notice.** The archived preparer stays the
preparer. `dunning_scope_context.created_by` is the account the import maps the
archived preparer to: the importing administrator's own account when the archived
preparer carried that sign-in address, otherwise the inactive placeholder account of
the clerk or second administrator who prepared the notice (it keeps the archived
name, has no credentials and cannot sign in). The importing administrator is never
recorded as the preparer of a notice they did not prepare. Normally `protect_dunning_context` binds the
preparer of a new context to the signed-in user. For the one row an import is
restoring it accepts another preparer: the import names that context's notice and
its archived preparer in the transaction-local setting
`app.organization_import_dunning_context` around that one insert, and the guard
accepts it only for an inactive account of the same organization whose password is
the unusable `!` the import writes for an archived user (a colleague deactivated in
the user list keeps their password and is no placeholder). Organization, selected
scope, the importing administrator's live `prepare` grant and the order (context
before its notice) are still required, and a context stays immutable
([ADR 0016](../adr/0016-import-names-the-restored-dunning-context-for-its-preparer.md)).

Rows are inserted in dependency order in one transaction under ordinary runtime
RLS and integrity guards. The frozen recipients of a statement's Abrechnungsspitze
(`settlement_run_recipient`, #901) name the resolution link of their statement
(`settlement_run_resolution`) by a key without an `id`, so the importer orders each after
its link explicitly; the link and its recipients are written by this one transaction, which
the database's rule that recipients are written once, with the link, requires. Original registration reuses its native validated
trigger; a transaction-local registration map supplies the chosen reference ID
while kind/hash/size and the new registration timestamp still come from the
native original/registration path. Registration time is local import provenance,
not a claim that registration occurred earlier. Files are restored through `put_document`, with upload, storage and
property/unit quotas. Rollback removes newly written files and all inserted rows.
The result reports restored row counts and the source-to-target entity ID map.

Missing dependencies, including a record named in a CSV import batch, produce
**422** with a German `message` and
`missing_dependencies` entries (`entity`, `source_ids`, `count`), also recorded
in the application import log. No domain rows or files are committed. Cycles and
historical configurations that cannot satisfy current custody/integrity rules
are also refused atomically. In particular, legacy scopes, historical revoked grants and private native invoice-upload
admissions require a dedicated reviewed restoration adapter. Invoice archives
currently list the unavailable `invoice_upload_admission` document IDs and are
refused before writes; ordinary import
must not forge historical authority or private evidence. Database refusals expose
only the entity/source IDs and a stable code, never SQL or target data.

Readable exports include explicit bank coverage successors on costs corrected
through reviewed allocations. Import continues to refuse reviewed documents
without their private admission and rejects an explicit successor submitted
without a native reviewed correction. Supported ordinary archives restore the
original bank link and derive remaining coverage from the ordinary cost versions.

A booked payment and its Storno name each other (`reverses_id` on the Storno,
`reversed_by_id` on the original), so neither row can be inserted first. Import
inserts the original unlinked, then its Storno, then sets `reversed_by_id` on the
original: the one change the payment immutability trigger allows on a booked row, and only
to the booked Storno of that original in the same organization (migration `0192`). Both
links are composite foreign keys with the organization (migration `0206`), not deferrable, so
the order above is what makes each insert and the update valid when it runs. The trigger checks the
link of every row that becomes booked, also when it is inserted as booked (migration `0207`), so the
original is inserted without it: a booked row inserted with `reversed_by_id` set is refused, since its
Storno would have to be booked before it. The database also refuses a booked Storno that does not mirror
its booked original (opposite direction, the same value in every column a Storno copies, the mandate
excepted as below), a second booked payment that names one original (migration `0208`) and a booked Storno
whose original is itself a Storno (migration `0209`); the import's own pair validation below runs first and
answers with a code before any row is written.
Every other column, including `value_date`, `booked_at` and `retention_until`, is
the archived value. Before any row is written the archived payments must form whole
pairs: two booked rows that name each other, with opposite `direction` and the same
value in every column a Storno copies from its original (bank account, property,
mandate, amount, value date, type, tenant, owner, lease, period, settlement run and
reserve links; the list is shared with `reverse_payment`). Only the mandate may
differ, and only by being set on the Storno when the original has none, because the
database derives it from the account's scope at insert. A Storno without its original,
an original without its Storno, two Stornos for one original, a `reversed_by_id` that
names a payment which does not reverse it, a reversed Storno, a draft in a pair, a
cycle that is not one reversal pair and a pair that differs in direction or in any of
those columns are refused with **422**, code `IMPORT_PAYMENT_REVERSAL_CHAIN`, entity
`payment` and the offending source IDs; nothing is written.

## Organization erasure

`POST /api/organizations/deletion` creates a request and returns a retention
preview by entity/count/latest deadline, erased categories, exact organization
name, a fresh export offer, and the German consequence notice. It returns
aggregates for private evidence, never its hidden row IDs or values. Immediately
before confirmation the UI strongly recommends a fresh export. Confirmation at
`POST /api/organizations/deletion/confirm` requires `organization_name` to match
exactly and recomputes retention. It begins a **seven-day cooling-off period**.
The organization is read-only, with a banner on every signed-in page; export,
logout and owner-admin cancellation remain available. `POST
/api/organizations/deletion/cancel` restores normal operation during this state,
including after the deadline if an operator run has failed or has not happened.
Cancellation and actual erasure serialize on the lifecycle lock; cancellation
cannot restore an organization whose erasure has already committed. Cancellation
changes only the status; the confirmation timestamp, original deadline and
retention snapshot remain as evidence. Direct runtime UPDATE permits only
`cooling_off` → `cancelled`. Guarded database entry points handle request and
exact-name confirmation, compute the retention snapshot and set the deadline
from the database clock plus seven days. Runtime SQL cannot supply a deadline or
mark an organization erased; execution belongs to the operator.

Deletion lifecycle transactions allow at most 30 seconds per lock acquisition,
preserving a stricter caller limit. A database lock timeout returns HTTP 409 with
`detail.code=LOCK_TIMEOUT` and the German message “Der Vorgang ist gerade durch
eine andere Aktion gesperrt. Bitte versuchen Sie es in Kürze erneut.” Retry after
the competing action finishes. Ordinary tenant transactions keep their previous
waiting policy. The deletion CLI tries each organization's advisory and lifecycle
row locks without waiting, reports contended organizations for retry, and continues
with the others; subsequent locks within an admitted erasure retain the 30-second bound.

The database write guard takes **no advisory lock**. It reads
`organization_deletion.status` with a plain SELECT on each statement's visible
state, without a transaction-local cache. Under READ COMMITTED, a write that
commits before the state change is visible is allowed; once cooling-off commits,
every later domain write is refused. Already-running statements are not drained.
Every organization table carries the lifecycle trigger. Audit insertion,
reset-token cleanup and lifecycle decisions are explicit exceptions inside the
trigger; lifecycle UPDATE additionally uses the cancellation-only transition
guard. The schema contract fails if a new organization table lacks the trigger.
The guard is an immediate BEFORE trigger, not a deferred commit constraint.
An SQL statement or flush rejected before the response starts returns 409.
Every mutation route commits its `get_db` dependency before the response starts
(function scope, enforced by `backend/tests/test_write_transaction_scope.py`): if
writes remain unflushed until that commit and cooling-off has become visible,
P0023 rolls back the transaction and the client receives the same 409 instead of
a 2xx response. Only writes left unflushed until dependency teardown can encounter
this commit-time case; an earlier successful statement is not checked again.
This allows runtime operations that hold an exclusive ACL lock on one connection
and attest through a second connection to complete. `/api/organizations/me` reads
organization/lifecycle state only. Its `import_available` flag describes an
administrator's ability to attempt an import; it does not certify emptiness.
The exclusive ACL lock and domain-table admission scan run only in the import
request, which refuses a nonempty destination atomically.

The operator runs `organization-deletion-run` after the deadline; see
[DEPLOY.md](../../DEPLOY.md#organization-erasure-and-retained-record-access).
The durable status becomes `deleted_pending_retention`. Every account is
inactive, credentials/contact data are neutralized, old sessions are invalidated,
and **nobody, including the former owner, can sign in**. Retained records have no
former-owner access path; only the operator can retrieve them during retention.

| Data | Implemented treatment |
| --- | --- |
| Confirmed costs, booked payments, finalized settlements/plans and their lines, issued dunning | Retain unchanged; explicit retention date or ADR-0012's provisional calendar-year-end + eight years |
| Saved originals (including attachments/issued letters), registry entries | Retain unchanged with original bytes; existing immutable-original guards stay in place |
| Audit, immutable source/security/allocation/computation evidence, resolution register | Retain unchanged; no privilege or trigger bypass for erasure |
| Link of a finalized WEG annual statement to its resolution, and the owners of the day of the resolution frozen with it | Retain unchanged to the later of the calendar-year end of the day of the resolution + eight years and the end of the statement (#1038); the statement, the resolution and its meeting are kept at least as long as required dependencies |
| Receipts of the computations of a statement or plan | Retain unchanged to the later of the calendar-year end of the recording (German time) + eight years and the end of the statement or plan computed (#1038); the statement or plan is kept at least as long |
| Required parent/profile/lease/ownership/property/bank dependencies | Preserve structural rows/FKs through the latest dependent deadline; only voucher ancestry binds a person's readable fields |
| Rows that an edge without a foreign key reads: ownership rows of a finalized WEG annual statement or economic plan (legacy owner-name rendering), bank lines paid for a confirmed cost, owner profiles named by a finalized asset report, frozen as a recipient of an Abrechnungsspitze or frozen into an issued unit notice | Retain unchanged to the end of the record that reads them, as raised by its lines, its link to the resolution and the receipts and dispositions that require it (#1293). The original property-wide ownership deadline remains. Only legacy statements and plans without usable frozen display names raise it for profiles named on statement lines or plan advances, including corrected rows on any unit of that property regardless of dates. Frozen statement recipients follow the statement independently |
| Imported bank lines that a retained record needs | Keep counterparty name, IBAN and purpose unchanged, readable for the operator only, through the line's retention end; a line whose retention end lies before the day of the run (the German calendar day) is scrubbed to `Gelöscht` ([details](#retained-imported-bank-dependencies)) |
| Persons without a binding or with every known binding expired | Preserve IDs/structural references; neutralize all ADR-0012 contact/address/bank fields and mark anonymized |
| Users and organization label | Preserve account IDs for audit references; neutralize contacts/credentials, deactivate everyone and neutralize the organization label |
| Mutable retained configuration text | Replace with `Gelöscht` or empty JSON; keep IDs/FKs, and replace assignment stable keys with `Gelöscht <row UUID>` to preserve uniqueness |
| Other unretained mutable rows, drafts, notes | Delete in dependency order; any database guard failure rolls back the transaction |
| Unreferenced document files and transient exports | Remove only after successful database commit; never remove retained URIs |

Both the record and personal-data deadlines of every cost booked from an invoice original
follow that original at least through its own deadlines (revision 0250, #1465). This covers
the cost named on the invoice and every cost linked through its allocation. A replacement
extends the original's deadlines to at least its own. For example, if an invoice dated
10.03.2021 replaces one dated 15.05.2019 with two costs, the original and both costs
stay through at least 31.12.2029.

The statement or plan deadline in this table includes extensions from later records (#1446).
For example, the lines, resolution link and frozen recipients of a 2024 Jahresabrechnung
made and resolved in 2025 end on 31.12.2033. A payment against it on 10.01.2026
extends all three to 31.12.2034. Tenant statement, Vermögensbericht and Wirtschaftsplan
lines likewise follow their own finalized parent. Computation receipts follow their statement
or plan, including the reference to the deactivated user who performed the computation.
These extensions leave individual person deadlines unchanged.

When checking the retained rows after erasure, include the payments and earlier statements
needed for take-backs and late bookings, even across several years (#1451). Their bank lines
and frozen owner names can therefore stay longer. A tenant statement also keeps the cost entry
and unit used for each vacancy share with saved person-days. Optional Rücklagenbuch labels can
fall back to the date and amount or an unavailable unit without extending the source deadline.

`organization_retention_catalog()` derives coverage from every public table
carrying `organization_id`, its primary key, runtime DELETE privileges, DELETE
policies and enabled DELETE triggers. Missing keys are unclassified and stop the
plan. Reviewed authorization/locking triggers do not imply immutable content;
unknown DELETE triggers conservatively retain their table. Conditional financial
guards keep confirmed/booked/finalized/issued rows (and adopted costs or quarantined
dunning history). Other delete-protected rows keep their structure and guarded content; mutable configuration text is minimized as listed below. The
planner closes over required foreign-key ancestors. The schema contract checks
every organization table, including newly created tables and newly attached guards.
Live `sepa_creditor`/`sepa_mandate` configuration is a deliberate mutable-consent
category: absence of a runtime DELETE action alone does not turn unused consent
into a retention binding. Their DELETE triggers only acquire input locks, so
unused rows are deleted; a required retained dependency still keeps them.

These formerly omitted tables are all **retained verbatim**, including existing
reason text, labels, identities, capabilities and source/context references:

| Tables | Delete protection |
| --- | --- |
| `person_data_domain`, `person_data_grant` | `protect_person_data_setup`: domain content is immutable; grants permit only one-way revocation |
| `property_data_domain`, `property_data_grant` | `protect_property_data_setup`: domain content is immutable; grants permit only one-way revocation |
| `dunning_scope_context` | `protect_dunning_context`: insert only |
| `property_source_admission` | `protect_property_source_admission`: insert only |
| `special_levy`, `special_levy_allocation` | `guard_special_levy`: append only; allocation basis frozen at creation |

These guards remain unchanged. Their references preserve a person's row and FKs,
but do **not** justify retaining readable person master data. Person deadlines
propagate separately from structural retention, starting only at confirmed or
adopted costs, booked payments, finalized settlements/plans and their lines,
issued or quarantined dunning, retained invoice originals and issued letter
documents. The closure follows their actual ancestors, plus the existing legacy
WEG/plan ownership fallback. Only a person reached from one of these voucher
categories with an unexpired voucher deadline remains verbatim and restricted.
Every other person is anonymized, including persons referenced by domains,
grants, dunning contexts or levy allocations. A new configuration reference
cannot extend an expired voucher's personal deadline. No immutable domain,
grant, source receipt or levy is rewritten.

The operator sets `SET LOCAL app.organization_erasure = 'on'` inside the erasure
transaction. Four authorization functions allow DELETE only when both
`current_user` **and** `session_user` are `app_migrator` and that flag is on:
`authorize_bound_financial_write`, `authorize_dunning_write`,
`guard_financial_source_input`, `guard_strict_financial_resource`.
The login check matters because these functions are `SECURITY DEFINER`.
`app_rw` cannot use the flag to acquire authority. `authorize_bound_payment_write`
fires only on UPDATE; erasure never updates payments, so it needs no exemption.
Declaration effect/review guards already admit their migration owner. Other
authorization-bearing DELETE guards also protect immutable evidence and are
left intact; their rows are retained.

The mutable policy guards `guard_knowledge_budget_policy` and
`guard_property_source_security` additionally admit a **reason-only UPDATE**
under the same operator checks; all other columns must be identical. Their
DELETE refusals and all financial/evidence immutability guards remain effective.
Migration 0147 replaces these six function bodies and removes the exact inserted
clauses on downgrade, restoring the previous definitions, ownership and grants.
No trigger is disabled. The setting expires with the transaction.

The following mutable retained fields are scrubbed. Hash verification excludes
these intended changes and their derived search vectors; other retained content
still has to match its pre-erasure hash, except for the personal event/receipt
payload changes described below, which are checked against the expected scrubbed
row instead. The one exception to the scrub is a bank line that a retained record
still needs on the day of the run: its three columns stay unchanged and its hash
covers them ([details](#retained-imported-bank-dependencies)).

| Table | Scrubbed columns |
| --- | --- |
| `bank_transaction` | `counterparty_name`, `counterparty_iban`, `purpose` (not for a line whose retention end is on or after the day of the run, the calendar day in German time, `Europe/Berlin`) |
| `tenant_profile`, `lease_agreement`, `owner_profile` | `notes` |
| `vendor` | `notes`, `tax_id`, `vat_id` |
| `owners_meeting` | `protocol_text`, `invitation_text` |
| `agenda_item` | `title`, `description` |
| `letter_template` | `name`, `subject`, `body` |
| `property_document` | `deed_reference` (mutable metadata; the original file is unchanged) |
| `property_assignment` | `stable_key`, `designation`, `location`, `description`, `details_json` |
| `property_legal_reference` | `reference_type`, `district`, `cadastral_district`, `field_number`, `parcel`, `sheet`, `details_json` |
| `property_rule` | `search_text` (and generated `search_vector`) |
| `property_rule_source` | `printed_page`, `section`, `quote`; `field_path` becomes NULL so sources on the same page remain distinct rows without a key collision |
| `approved_fact_source` | `search_text` (and generated `search_vector`) |
| `knowledge_budget_policy`, `property_source_security` | `reason` only |

Editable profile, lease, vendor and owner fields are scrubbed even when their rows
must survive as dependencies of immutable evidence or expired vouchers. Their
free text and identifiers are not themselves frozen voucher content. The catalog
inventory below checks every retained text/varchar/JSON column, including parents
kept only by the recursive FK closure. Meeting invitation/protocol text and agenda
titles/descriptions are mutable source content and are scrubbed even when a
registered resolution requires those rows to survive.
`allocation_proposal_line.description` and `context_decision.comparison_note`
are guarded insert-only evidence and remain unchanged.

Retention keys, legal bases, deadlines and content hashes are persisted in the
deletion record. Active-bound person processing flags may change; expired-bound personal fields are
anonymized under ADR-0012 §5. Their structural keys remain for immutable references.
Retained voucher and
source contents do not. The CLI retries post-commit file cleanup for completed
organizations on every invocation, so an interrupted cleanup is recoverable.
Each organization has its own session/transaction. A failure logs its organization
ID, rolls back its database work and continues with the next organization. The
CLI counts a committed erasure once, including when file cleanup fails. It reports
these IDs as **erased, file cleanup pending/retry**, separately from failed database
erasures, and exits **1** if
any organization or post-commit cleanup failed (otherwise **0**). A failed
database erasure stays due in `cooling_off`; rerun `organization-deletion-run` to
retry it, or cancel through the existing owner-admin action before erasure commits.
Database failure never deletes files. Storage errors before commit refuse the
run; a post-commit filesystem error needs a CLI retry while login stays blocked.
Expiry does not automatically purge immutable evidence: that remains a separate
operator/legal decision under [ADR-0012](../adr/0012-gdpr-erasure-vs-gobd-retention.md).
Its provisional retention durations still require the documented domain sign-off.

### Retained imported bank dependencies

Migration 0153 classifies `bank_transaction` as `conditional` with `retain_when`
`false`: it seeds no independent voucher or person deadline. The existing
recursive FK closure retains a bank line only when retained evidence needs it,
including booked payments and drafts kept by immutable `accounting_scope_binding`
rows. Its account remains a required parent. Unreferenced lines are erased.
The existing composite `ON DELETE RESTRICT` FK keeps organization, account and
line coherent. Erasure neither clears a payment's bank reference nor rewrites a
payment or scope binding. Their bytes and hashes stay unchanged; bank IDs,
dates, amounts, status and `import_hash` also stay unchanged. The refusal
“Imported payment draft follows retained bank movement” remains accurate.

**Counterparty name, IBAN and purpose** follow the owner decision of 2026-11-08
on #419 (implemented by #1056, no migration), the same treatment as a person bound
by a booking ([ADR-0012](../adr/0012-gdpr-erasure-vs-gobd-retention.md)). The
retention plan names for every retained line the latest retention end of the
records that need it (a booking, a draft bound by an immutable scope binding, a
confirmed cost, the Storno that requires a reversed original). A line whose end is
**on or after the day of the run** keeps the three columns unchanged: no byte of the
row is written, a `NULL` stays `NULL`, and the retained-record hash of the line
covers the three columns, so a rewrite during the run refuses it with “Retained
record changed during erasure” and rolls everything back. The retained line is as
unreachable as every retained row: the former owner has no session, and only the
operator reads it through the migrator connection, by the keys recorded in
`organization_deletion.retention`. A line whose end lies **before the day of the
run** is still returned by the plan, because the expired voucher that needs it
still exists, and has its three columns replaced by `Gelöscht`, also where a value
was `NULL`; its hash leaves them out. Unreferenced lines are deleted. Nothing
overwrites a kept line after its end: expiry does not purge (ADR-0012 §5, trigger
open). The text copies in audit payloads are scrubbed as before (out of scope of
#1056).

The property's own bank account is an existing structural dependency and stays
byte-for-byte unchanged, including IBAN/BIC, label and bank name. Its existing
used-account, scope and source guards remain unchanged. No account scrub is
needed to scrub the imported counterparty fields; these are different records.
Migration downgrade restores the exact previous catalog, owner and grants.
No payment or scope-binding guard changes.

**Operator user check, using synthetic data only:**

1. Hold `/tmp/verwalino-testdb.lock` for a manual test-stack run, source
   `scripts/test-env.sh` and use only `infra-postgres-1` on `127.0.0.1:55432`.
   Create two isolated organizations and a rental lease starting 2026-01-01 in
   each. Record their UUIDs. Do not use the unfiltered operator CLI on shared
   test data. Use disposable local document storage for this run.
2. In each organization create a `LAUFEND` account with label `Private account
   holder`, IBAN `DE89370400440532013000`, BIC `COBADEFFXXX` and bank name
   `Private bank contact`. Import this UTF-8 semicolon CSV through
   `POST /api/bank-accounts/{account_id}/imports?dry_run=false` (multipart `file`):

   ```csv
   Buchungstag;Wertstellung;Betrag;Name;IBAN;Verwendungszweck;Währung
   01.02.2026;01.02.2026;700,00;Unregistered Payer;DE89370400440532013000;Private rent reference;EUR
   03.02.2026;03.02.2026;15,00;Unlinked Payer;;Private unassigned reference;EUR
   ```

3. Find the 700.00 line with `GET /api/bank-transactions?bank_account_id=...`.
   Assign it through `POST /api/bank-transactions/{id}/assign`, with one `lines`
   item: `payment_type=KALTMIETE`, `amount="700.00"`, the organization's tenant
   profile and lease UUIDs, `period_year=2026`, `period_month=2`. This assignment
   already books the rent payment. Leave the 15.00 line unassigned. Save the full
   payment row, its retained hash, both bank rows and the account row as a
   before-comparison, scoped to these UUIDs.
4. For the first organization only, request `POST /api/organizations/deletion`
   and confirm its exact name through `/api/organizations/deletion/confirm`.
   Run the existing operator erasure for that UUID after its seven-day deadline.
   In the disposable test harness, call `run_deletion` with test time eight days
   ahead instead of waiting; do not alter the stored deadline or database clock.
5. Inspect only the recorded UUIDs as the operator: the booked payment and its
   hash are identical; its bank line exists in the same organization/account,
   byte for byte as before: `Unregistered Payer`, `DE89370400440532013000` and
   `Private rent reference` are still readable (a booking of 2026 is retained to
   2034-12-31); the own-account row is unchanged. The unassigned
   15.00 line is absent. The second organization's bank/account rows, including
   its unassigned line, are byte-for-byte unchanged. The former first owner
   receives 401 from `/api/auth/session` and from `GET /api/bank-transactions`.
6. For the draft variant, use a reviewed WEG account scope, import an outgoing
   1200.00 line and assign `RUECKLAGENENTNAHME` without payout evidence. The
   scope-bound draft and its immutable binding survive unchanged; its bank
   line keeps its text too (retained to the binding's end) and its own-account
   row remains unchanged.
   An unscoped unsupported payout draft and its otherwise unneeded bank line are
   erased instead.
7. For the end of the retention, import a line with value date 2016 and assign it
   to a lease valid since 2016: its booking was retained to 2024-12-31, so after
   the run its three fields read `Gelöscht` while amount, dates, status and import
   hash are unchanged. Reverse such a booking in 2026 first: the Storno runs to
   2034-12-31 and requires its original, so the line keeps its text. An
   acceptance instance runs the operator step with
   `scripts/acceptance-env.sh erase-organization <name>`, which executes the run
   eight days ahead; the retained text is then read by the operator in the test
   database, never through the product.

The deterministic executable counterpart creates these isolated organizations,
imports/assigns through HTTP and executes the real erasure with that later test
time. It also checks the FK refusal, draft refusal text, full voucher hashes,
foreign unlinked rows and the existing scope-bound/cancelled-draft behavior:

```sh
make test-backend PYTEST_ARGS="-q tests/test_organization_deletion.py tests/bdd/test_organization_deletion.py -k 'keeps_the_text_of_imported_bank_lines or keeps_bank_text_to_the_latest or refuses_when_a_kept_bank_line or erasure_keeps_payment_retention_conditional or imported_rent_vouchers'"
```

This Make target owns the shared test-DB lock itself; stop a manual stack and
release its lock before running it. It uses synthetic fixtures and temporary
storage and needs no production access. Independent blind acceptance on the PR
state remains the maintainer's pre-merge check.

### Catalog survivor contract

The catalog test covers **every** text/varchar/JSON column of retained roots,
conditional vouchers, identity rows and their recursive FK parents. There is no
column-name filter. Each column must be scrubbed (including the personal-payload
contract below) or appear in this explicit survivor inventory. New tables and
columns therefore require a classification. These are field-level outcomes;
this inventory does not authorize additional retention or rewriting evidence.

The table includes technical enums, keys, digests and storage identities as well
as personal content. Voucher/original and guarded review content remains under
the existing retention decision. Mutable structural source fields that survive
are described explicitly. `person` remains verbatim only while a voucher binding
is unexpired; `user` values are always replaced as described below. The legal
register's `challenge_annotation` remains editable legal evidence under ADR-0011,
not an immutable field; a separate minimization policy remains an owner decision.

| Table | Surviving text/JSON columns | Reason or transformation |
| --- | --- | --- |
| `lease_agreement`, `lease_rent_change` | `advance_mode` | Controlled advance-mode vocabulary. |
| `access_coverage_review` | `manifest_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `access_coverage_snapshot` | `manifest`, `manifest_digest`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `access_disposition_acceptance` | `assessment`, `assessment_digest`, `manifest_digest`, `reason`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `access_grant_acceptance` | `proposal_digest`, `results` | Retained source, scope or review evidence and its technical provenance. |
| `access_grant_proposal` | `changes`, `manifest_digest`, `proposal_digest` | Retained source, scope or review evidence and its technical provenance. |
| `accounting_scope` | `label`, `origin`, `scope_type` | Retained source, scope or review evidence and its technical provenance. |
| `accounting_scope_binding` | `origin`, `reason` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_correction` | `impact_snapshot`, `preview_digest`, `reason`, `request_digest`, `source_variant`, `transition_kind` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_correction_completion` | `basis`, `basis_digest`, `reason`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_correction_context` | `context`, `parent_digest` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_correction_impact` | `snapshot` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_integrity_attestation` | `content_sha256`, `request_digest`, `verification_method` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_proposal` | `allocation_kind`, `financial_state`, `reason`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_proposal_line` | `category_code`, `category_label`, `description` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_set` | `content_sha256`, `duplicate_snapshot`, `financial_state`, `kind`, `reason`, `request_digest`, `source_variant`, `transition_kind` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_source_claim` | `source_sha256` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_treatment_line` | `documentary_basis`, `expense_intent`, `markers`, `owner_distribution_key`, `tax_intent`, `tenant_distribution_key`, `tenant_treatment` | Retained source, scope or review evidence and its technical provenance. |
| `allocation_treatment_review` | `financial_state`, `marker_policy`, `reason`, `request_digest`, `snapshot`, `snapshot_digest` | Retained source, scope or review evidence and its technical provenance. |
| `approved_fact_source` | `approved_value_json`, `field_key`, `printed_page`, `quote`, `section`, `status`, `subject_kind`, `value_fingerprint` | Retained source, scope or review evidence and its technical provenance. |
| `assignment_proposal` | `blockers`, `method`, `reason`, `request_digest`, `state` | Retained source, scope or review evidence and its technical provenance; `blockers` is an array of structured blocker codes. |
| `attachment` | `archive_reason`, `content_sha256`, `mime_type`, `original_filename`, `storage_backend`, `storage_uri`, `title` | Retained original content, metadata and storage identity. |
| `audit_event` | `action`, `entity_type`, `prev_event_hash` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `bank_account` | `account_type`, `bank_name`, `bic`, `iban`, `label` | Required own-account identity of retained financial records; unchanged by bank-line erasure. |
| `bank_transaction` | `import_hash`, `status` | Technical import digest and reconciliation status; counterparty and purpose fields stay unchanged while the line's retention runs and are scrubbed from a run after its end. |
| `context_decision` | `comparison_note`, `method`, `quotation`, `request_digest`, `snapshot`, `snapshot_digest`, `xml_path` | Retained source, scope or review evidence and its technical provenance. |
| `cost_entry` | `document_number`, `owner_distribution_key`, `source`, `status`, `tenant_apportionable`, `tenant_distribution_key` | Frozen voucher content, accounting classifications and computation provenance. |
| `commercial_preallocation` | `commercial_reason` | Shared position-allocation evidence. The existing guard-based catalog retains the protected rule; normal organization erasure preserves it and the statement's frozen copy under the existing retention decision. |
| `coverage_declaration` | `component`, `reason`, `source_document_ids`, `source_revision`, `state`, `values` | Retained source, scope or review evidence and its technical provenance. |
| `declaration_extraction_run` | `document_model_name`, `error_code`, `harness_version`, `model_name`, `prompt_version`, `provider`, `schema_version`, `status` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `declaration_import` | `approval_idempotency_key`, `approval_request_digest`, `approval_result_json`, `current_stage`, `error_code`, `error_message`, `lease_owner`, `mode`, `status` | Retained source, scope or review evidence and its technical provenance. |
| `declaration_import_document` | `document_role` | Retained source, scope or review evidence and its technical provenance. |
| `declaration_import_pass` | `safe_metadata` | Retained source, scope or review evidence and its technical provenance. |
| `declaration_queue_request` | `operation` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `declaration_review_context` | `prior_resolutions` | Retained source, scope or review evidence and its technical provenance. |
| `declaration_review_receipt` | `operation`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `document_cost_link` | `link_role` | Retained source, scope or review evidence and its technical provenance. |
| `document_ref` | `content_sha256`, `mime_type`, `source_kind` | Retained source, scope or review evidence and its technical provenance. |
| `dunning_batch` | `request_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `dunning_notice` | `frozen_display_names`, `included_items`, `interest_snapshot`, `note`, `status` | Frozen voucher content, accounting classifications and computation provenance. |
| `dunning_quarantine_disposition` | `reason`, `snapshot_digest` | Retained source, scope or review evidence and its technical provenance. |
| `dunning_scope_context` | `origin`, `reason` | Retained source, scope or review evidence and its technical provenance. |
| `duplicate_comparison` | `evidence`, `financial_state`, `reason`, `request_digest`, `verdict` | Retained source, scope or review evidence and its technical provenance. |
| `duplicate_exception_dependency` | `cause`, `evidence` | Retained source, scope or review evidence and its technical provenance. |
| `economic_plan` | `engine_version`, `snapshot_payload`, `snapshot_sha256`, `status` | Frozen voucher content, accounting classifications and computation provenance. |
| `economic_plan_line` | `cost_category_code`, `cost_group`, `distribution_key`, `label`, `line_type`, `note` | Frozen voucher content, accounting classifications and computation provenance. |
| `exception_case` | `cause` | Retained source, scope or review evidence and its technical provenance. |
| `exception_case_event` | `action`, `request_digest`, `resolution_state`, `workflow_state` | Retained source, scope or review evidence and its technical provenance. |
| `exception_completion` | `basis`, `basis_digest`, `comparisons`, `dispositions`, `policy`, `reason`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `exception_completion_member` | `disposition` | Retained source, scope or review evidence and its technical provenance. |
| `exception_dependency` | `cause` | Retained source, scope or review evidence and its technical provenance. |
| `extraction_revision` | `content_sha256`, `error_code`, `payload`, `processor_version`, `schema_version`, `status`, `validation_status` | Retained source, scope or review evidence and its technical provenance. |
| `field_evidence` | `bbox`, `field_name`, `locator_status`, `method`, `quotation`, `validation_status`, `value`, `value_type`, `xml_path` | Retained source, scope or review evidence and its technical provenance. |
| `financial_computation_attestation` | `operation`, `state`, `subject_kind` | Retained source, scope or review evidence and its technical provenance. |
| `financial_computation_receipt` | `operation` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `intake_batch` | `request_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `intake_extraction_job` | `error_code`, `status` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `intake_extraction_retry` | `reason` | Retained source, scope or review evidence and its technical provenance. |
| `intake_item` | `client_item_key`, `content_sha256`, `filename`, `mime_type` | Retained source, scope or review evidence and its technical provenance. |
| `intake_original` | `content_sha256`, `mime_type`, `storage_backend`, `storage_uri`, `storage_version` | Retained original content, metadata and storage identity. |
| `intake_upload_admission` | `payload_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `invoice_document` | `content_sha256`, `extraction_payload`, `mime_type`, `original_filename`, `processing_error_code`, `processing_status`, `status`, `storage_backend`, `storage_uri`, `storage_version` | Retained original content, metadata and storage identity. |
| `invoice_processing_attempt` | `error_code`, `processor_version`, `status` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `invoice_review_revision` | `content_sha256`, `currency`, `document_kind`, `document_number`, `reason`, `request_digest`, `review_scope`, `seller_name` | Retained source, scope or review evidence and its technical provenance. |
| `invoice_upload_admission` | `payload_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `legal_document_assent` | `document`, `version` | Versioned contract-conclusion evidence (terms and AV-Vertrag assent); retained unchanged, only the user reference is anonymized at erasure. |
| `letter_document` | `body`, `content_sha256`, `recipient_name`, `storage_uri`, `subject` | Retained original content, metadata and storage identity. |
| `logical_document` | `content_sha256`, `origin`, `reason`, `request_digest`, `review_state` | Retained source, scope or review evidence and its technical provenance. |
| `management_mandate` | `label`, `mandate_type` | Required mandate identity and type. |
| `mandate_document` | `archive_reason`, `content_sha256`, `doc_type`, `mime_type`, `original_filename`, `scope_reason`, `storage_backend`, `storage_uri`, `title` | Retained original content, metadata and storage identity. |
| `mandate_legacy_observation` | `snapshot_digest` | Retained source, scope or review evidence and its technical provenance. |
| `mandate_quarantine_disposition` | `reason`, `snapshot_digest` | Retained source, scope or review evidence and its technical provenance. |
| `mapping_version` | `identifier_kind`, `identifier_value`, `policy`, `reason`, `request_digest`, `source_basis`, `state` | Retained source, scope or review evidence and its technical provenance. |
| `master_import_batch` | `request_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `membership` | `role` | Historical role classification; account access is disabled. |
| `operation_receipt` | `key`, `operation`, `request_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `outbox_delivery` | `consumer`, `error_code`, `status` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `outbox_event` | `effect_key`, `event_type` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `owners_meeting` | `location`, `meeting_type`, `status` | Meeting location and lifecycle classifications; invitation/protocol text is scrubbed. |
| `payment` | `direction`, `note`, `payment_type`, `status` | Frozen voucher content, accounting classifications and computation provenance. |
| `person` | `bank_name`, `bic`, `city`, `company_name`, `email`, `first_name`, `iban`, `last_name`, `phone`, `street`, `zip_code` | Identity fields survive only with an unexpired voucher binding; otherwise anonymized. |
| `person_data_domain` | `label`, `reason_code` | Retained source, scope or review evidence and its technical provenance. |
| `person_data_grant` | `capabilities`, `reason_code` | Retained source, scope or review evidence and its technical provenance; capability arrays contain authorization codes. |
| `property` | `city`, `federal_state`, `management_type`, `mea_scale_status`, `name`, `street`, `zip_code` | Required property identity/address and structural classifications. `federal_state` is a nullable, constrained two-letter state code retained as coarse holiday/jurisdiction evidence, never free text. |
| `property_assignment` | `assignment_type`, `status` | Structural type/status; editable identifiers and text are scrubbed. |
| `property_creation_receipt` | `request_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `property_data_domain` | `label`, `reason` | Retained source, scope or review evidence and its technical provenance. |
| `property_data_grant` | `capabilities`, `reason` | Retained source, scope or review evidence and its technical provenance; capability arrays contain authorization codes. |
| `property_document` | `content_sha256`, `doc_type`, `mime_type`, `original_filename`, `storage_backend`, `storage_uri`, `title` | Retained original content, metadata and storage identity. |
| `property_document_relation` | `relation_type`, `status` | Retained source, scope or review evidence and its technical provenance. |
| `property_knowledge_query_run` | `error_code`, `model`, `outcome`, `provider`, `status` | Provider/model/status and structured error metadata; no question/answer text is stored here. |
| `property_legal_reference` | `status` | Structural status; editable reference text is scrubbed. |
| `property_rule` | `effect_json`, `scope_json`, `stable_key`, `status`, `summary`, `title`, `topic` | Retained source, scope or review evidence and its technical provenance. |
| `property_rule_relation` | `relation_type` | Retained source, scope or review evidence and its technical provenance. |
| `property_source_admission_review` | `content_sha256`, `reason`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `property_source_classification` | `content_sha256`, `decision`, `reason`, `request_digest`, `source_context_digest` | Retained source, scope or review evidence and its technical provenance. |
| `property_source_security` | `mode` | Security-mode enum; mutable reason is scrubbed. |
| `resolution` | `majority_type`, `result`, `wording` | Registered resolution wording and voting classifications. |
| `reserve_ledger_entry` | `component`, `reason` | Immutable reserve classification and audited correction/funding evidence; retained without rewriting. |
| `resolution_register_entry` | `challenge_annotation`, `location`, `wording` | Legal register wording/location and mutable challenge annotation (ADR-0011). The non-text `resolution_date` is immutable meeting-date evidence; it and the separate `entry_date` survive export/import and retention unchanged. |
| `runtime_budget_attestation` | `policy`, `policy_digest` | Retained source, scope or review evidence and its technical provenance. |
| `runtime_budget_review` | `policy`, `policy_digest`, `reason`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `scope_control_event` | `mode` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `scope_grant` | `capabilities`, `reason` | Retained source, scope or review evidence and its technical provenance; capability arrays contain authorization codes. |
| `scope_migration_exception` | `code`, `evidence` | Retained source, scope or review evidence and its technical provenance. |
| `scope_payment_reconciliation` | `reason`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `scope_payment_reconciliation_item` | `source_digest` | Retained source, scope or review evidence and its technical provenance. |
| `settlement_line` | `cost_category_code`, `distribution_key`, `label`, `line_type`, `note` | Frozen voucher content, accounting classifications and computation provenance. |
| `settlement_run` | `advance_payments_source`, `heating_advance_payments_source`, `engine_version`, `run_type`, `snapshot_payload`, `snapshot_sha256`, `status` | Frozen voucher content, accounting classifications and computation provenance. |
| `settlement_run_recipient` | `owner_name` | The owner's name frozen on the day of the resolution as a recipient of a statement's Abrechnungsspitze (#901), retained with the statement like the addressee of a dated document (migration 0218) and never rewritten; the person of a recipient is bound for as long as the statement is retained. |
| `source_partition_revision` | `content_sha256`, `reason`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `source_security_authorization` | `previous_mode`, `target_mode` | Retained source, scope or review evidence and its technical provenance. |
| `source_security_transition` | `assessment_digest`, `manifest_digest`, `previous_mode`, `reason`, `request_digest`, `target_mode` | Retained source, scope or review evidence and its technical provenance. |
| `unit` | `building_part`, `location`, `number`, `usage_type` | Required unit identity/location and usage classification. |
| `user` | `display_name`, `email`, `password_hash` | Replaced by pseudonymous email/display name and unusable password sentinel; no original contact or credential survives. |
| `visual_disclosure_attestation` | `content_sha256`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `visual_disclosure_event` | `kind`, `request_digest` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |
| `visual_extract_artifact` | `content_sha256`, `reason`, `renderer_profile`, `request_digest`, `source_sha256`, `storage_backend`, `storage_uri`, `storage_version` | Retained source, scope or review evidence and its technical provenance. |
| `visual_extract_attestation` | `payload`, `request_digest` | Retained source, scope or review evidence and its technical provenance. |
| `workflow_job` | `error_code`, `kind`, `status` | Technical operation/status/error codes, keys and digests; personal event payloads are scrubbed separately. |

### Decided: personal event and receipt payloads are scrubbed

The owner decision of 2026-10-31 is implemented by the
[ADR-0003 amendment](../adr/0003-gobd-immutability-mechanism.md#amendment--2026-10-31-personal-audit-payloads-during-organization-erasure)
and [ADR-0012 §4](../adr/0012-gdpr-erasure-vs-gobd-retention.md#4-anonymization-anonymize).
After person anonymization, the operator run replaces personal payload references
with `Gelöscht`, including `mail_prepared.email` and `mail_prepared.person_id`
inside `audit_event.payload_diff`. It covers persons without a binding or with
all bindings expired, plus former users' email addresses. The walk includes
every nested object/list, dictionary key and metadata value:

- Whole string values matching an erased identity are replaced after case and
  whitespace normalization, URL decoding, IBAN/phone formatting normalization,
  and UUID normalization (with or without hyphens). Names are matched as full
  names assembled from their parts, not individual name fragments.
- Inside longer strings, only erased emails, IBANs, UUIDs and phone numbers are
  replaced, with token boundaries. Full names are not substring patterns.
- ZIP, city, street and house-number values are never global replacement tokens.
  Structured personal/address fields are neutralized only in the erased
  person's entity context. Property addresses, dates, amounts (`12345.00`) and
  ordinary words (`a short note`, `Berlin`) survive.
- Known residuals: a full name inside longer free text survives (`Brief an Hans
  Müller`), as does a single name part (`Müller`, `Müller-Lüdenscheidt`) or a
  name inside another word (`Müllerstraße 5`); phone numbers are matched only
  from seven digits, and only in the stored formatting (a stored `030 1234567`
  does not match `+49 30 1234567`); a retained person with the same full name as
  an erased person, or a matching former-user email, is scrubbed as well.

A voucher-bound person's own entries remain unchanged, but that context does
not exempt another erased person's identifiers. Audit events about an entity
in the mutable-text scrub set also neutralize its scrubbed column keys
structurally, including meeting invitations/protocols, agenda titles/descriptions,
notes and reasons; matching the text against a person record is unnecessary.

The catalog inventory of retained event/receipt/batch/attempt JSON and text
columns identifies these personal-content columns. These are scrubbed separately
from the survivor columns above:

| Table | Payload columns eligible for personal-data scrubbing |
| --- | --- |
| `audit_event` | `payload_diff` (including `mail_prepared` and `mail_completed`) |
| `declaration_review_receipt` | `response` |
| `dunning_batch`, `master_import_batch` | `result` |
| `exception_case_event`, `intake_retry_receipt`, `scope_control_event`, `visual_disclosure_event` | `reason` |
| `financial_computation_receipt` | `state` |
| `intake_batch` | `manifest` |
| `intake_extraction_attempt`, `job_attempt`, `outbox_delivery_attempt` | `result` |

The same inventory classifies technical enums, operations, request keys/digests,
hashes, versions and status fields as survivors. Within an eligible payload,
these keys still participate in the recursive walk: a value or dictionary key
that actually identifies an erased person is scrubbed. `invoice_processing_attempt`,
`operation_receipt`, `outbox_event` and `property_creation_receipt` contain only
such technical/structural fields. `mail_prepared` is an audit action, not a
separate table. Its request/message identifiers, delivery state, preparation and
completion times, PDF hash, storage URI and byte size stay. Original PDFs remain
retained originals; this decision changes payload minimization, not voucher
retention or original bytes.

Only the actual `app_migrator` login with the transaction-local erasure flag can
use the payload-only guard exception during the locked erasure. Rows, event
types, IDs, actor structure and timestamps remain during erasure. Outside that
exception, only an actor-only UPDATE to NULL is permitted, preserving the user
FK's `ON DELETE SET NULL`. An actual `app_migrator` login can still DELETE audit
rows for operator/test cleanup as before 0147; runtime DELETE protection remains
grant-based, with a trigger backstop. Runtime roles retain no UPDATE/DELETE
grants even with the flag. Changed JSON objects
record `_organization_erasure.scrubbed_at`; text fields use the neutral marker
and the run's completion time. The integrity snapshot verifies the expected
scrubbed row and records its post-scrub hash, preserving all non-payload fields.
Historical `prev_event_hash` values stay; the marker records a deliberate payload
discontinuity and does not certify an old hash against changed bytes. Retained
receipts remain operator-only.

## Person binding categories

The private `person_retention_categories()` catalog (0159) defines the financial
roots that propagate personal retention in the organization plan. Individual
status/export and the database person-erasure command consume its direct
bindings as well. Revision 0160 also shares the evidence-date calculation,
including the existing later-of-invoice/service rule and retained originals. A
confirmed manual invoice dated in 2020 for services in 2017 retains its supplier
through 2028 in both individual and organization decisions. Missing original
retention dates keep the existing original-metadata fallback. Recipient-specific
settlement/plan lines use their own dates and parent period, without inheriting
a different recipient's later line. A booked payment's structured tenant/owner recipient remains
readable during retention, including for outgoing repayments. Existing
`retention_until` values govern; historical missing payment deadlines follow the
existing value-date year-end rule. No payment row, amount, recipient link,
original, finalized snapshot or digest is rewritten by this reconciliation.
Expired and absent bindings allow personal anonymization. Generic organization
FK dependencies, retained source/letter roots and the legacy owner-name fallback
remain additional operator-only dependencies. Individual disclosures still
require complete person, financial and source access; hidden payments cannot be
mistaken for absent retention. Incidental reserve free-text scrubbing is separate
from this binding rule.

Revision 0251 (#1128 E1) includes the nullable unit/group address (`addressee_unit_id`, `addressee_since`) of a settlement line. The import maps the unit id with the other foreign keys and keeps the date. Frozen WEG statement blocks also carry unit and owner profile identities, which the export includes only with their referenced records and the import checks before remapping and rehashing the payload. Earlier owner-addressed lines retain their original meaning.
