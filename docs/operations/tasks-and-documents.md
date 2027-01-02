# Tasks and documents

Operational tasks, stored originals, correspondence, accounting exports, and master-data imports.

Payment and cost CSV lists are covered in [bank and payments](bank-and-payments.md#payment-and-cost-lists-as-csv).

## Tasks API

`/api/tasks` offers organization-bound creating, reading, partial updating, and
deleting of operational tasks. Title is required (max. 255 characters), note at most
10,000 characters; due date is optional, completing and reopening are
permitted. Without `assigned_user_id`, the task is assigned to the current user;
new assignments require an active member of the same organization.
Assignees who later become inactive do not make existing tasks disappear.

The paginated list returns `{items,next_offset}` (default 50, maximum 100) and
combines property, unit, lease, user, completed, and `due_until` filters.
The date limit is inclusive and excludes undated tasks. Unit
and lease derive their parents server-side. To detach a task completely,
all three parent IDs are explicitly set to `null`. Changes require
prepare permissions on old and new sources; global tasks need no
financial scope. OwnerAdmin/Clerk write, Readonly reads, unknown live roles
are rejected. Success responses follow only after the commit. These tasks
are deletable operational data, not immutable financial originals.

Under **Aufgaben** (tasks) (`/aufgaben`), tasks can be filtered, edited,
completed, reopened, and deleted. **Aufgabe anlegen** (create task) in property and unit
takes over the loaded context but saves only after deliberate confirmation.
The assignee is selected from actual organization members;
Readonly members see no write actions. **Zurück** and **Weiter** appear only when
there is a page in that direction.

Tasks filters (`/aufgaben`), the Letters form (`/briefe`) and the Reports property
selector (`/berichte`) fit a 360 px screen before and after choosing long property
names. Native option lists retain the full names; Tab and the selection keys remain
usable. The desktop layout keeps its existing columns. The browser regression in
[`property_selectors.feature`](../../features/property_selectors.feature) exercises
empty, long and short selections at 360 and 1280 px with synthetic properties.
The Tasks create/edit dialog also keeps its controls, select arrow and focus outline
inside the dialog at both widths. Changing the property preserves title, note, due
date and assignee; Save persists the chosen values and Cancel discards unsaved edits.
Its browser checks measure the dialog itself, including empty, long and short choices.

### Work overview

Open **Heute** for open tasks through the next seven Berlin calendar days and due
or overdue entries from the deadline monitor. **Objekt**, **Meine Aufgaben** and
**Fristen** narrow the list. The organization-wide **Überfällige offene Posten**
entry remains visible when you select a property. A positive count calls for action
under **Überfällig**, contributes one entry to **Fristen überfällig**, and shows the
**Überfällig** status in the Fristenmonitor. **Überfällige Posten** displays the
number of individual overdue items. When deadline results are missing, the counts say so.
„Beleg-Aufbewahrung“ counts released receipts only, because the retention period starts with the release; without one
it reads „Noch keine freigegebenen Belege; die Aufbewahrungsfrist beginnt mit der Freigabe.“
**Vorgänge suchen** matches names, titles and available
record context, including lease dates in the displayed German date format. The task list has no total, so a count reads “auf dieser Seite” as soon
as there is more than one page, and “weitere vorhanden” while another page follows.
Deadline entries appear once, with the first page. Overdue tasks on a later page appear
when you open that page with **Weitere Aufgaben** (**Weitere Aufgaben durchsuchen** while
searching); **Vorherige Aufgaben** returns. Undated and later tasks are available under
**Alle Aufgaben**, even when no tasks are due. If a task page fails to load,
use **Aufgaben erneut laden** in the error message or return to the previous
page with **Vorherige Aufgaben** when available.

Select a record to open its dossier. On a phone, use the browser’s Back button or
**Zurück zur Arbeitsübersicht** to return to the same search, filters and record.
An owner/admin or clerk can use
**Erledigen**; the sentence beside the button and its accessible name give the task’s
title. The list refreshes after each attempt. If completion fails, the message
stays visible even when someone else has already completed the task and it
disappears from the list. A reader
can open the authorized task list. For deadline entries, follow **Fristenmonitor
öffnen**. Choose the accounting scope again there when required.

Select a readable WEG accounting scope for the task’s property to view a linked
unit’s Hausgeld in scoped organizations. In a legacy unscoped context the unit
statement uses the authorized finalized plan directly. The dossier lists monthly
expected, paid and open amounts through the reference date. **Saldo der Einheit (inkl. Sonderzahlungen)**
shows the statement balance for that period. Positive balances are amounts owed by the unit,
and negative balances carry “(Guthaben)” as on the unit account page.
For mixed properties, choose a WEG scope that covers the unit when the organization
requires an accounting scope. A missing or mismatched scope displays the same hint as on
a pure WEG property. While the unit's membership is being checked, Hausgeld displays a
loading message. When the check fails, the dossier reports that it could not verify the
unit's membership and asks you to reload the page. A unit known to be outside the chosen WEG
scope and tasks linked to a lease on a mixed property have no Hausgeld section.
Loading, absent plan data, unavailable scope and failed reads have separate messages.

Tasks remain usable while financial deadlines are pending or unavailable.
`GET /api/fristen/context` checks whether a deliberate scope selection is necessary.
The [browser scenario](../../features/responsive_property_dashboard.feature)
covers search, selection, return and completion. The [T42 browser check](../../scripts/acceptance/t42_tasks_browser.cjs)
also verifies completion and reload with an explicitly chosen scope.

## General document storage

`/api/attachments` manages original files for a property, optionally additionally
for a unit, lease, or person. Upload and archiving require prepare permissions,
metadata requires read permissions, and downloads require export permissions on all linked sources.
Lists are paginated and hide archived entries by default.
Archiving with a justification is final and deletes neither the original nor the metadata;
replacing, re-linking, and deleting are not provided.

Files up to 25 MiB are stored in the existing organization-isolated, content-addressed
DocumentStore. Downloads verify key, SHA-256, and length and deliver
exactly the verified bytes with safe filenames and `nosniff`. Inline display is possible only for
PDF, PNG, and JPEG files detected by their signature; other content
is offered as a download. A failed database operation rolls back
metadata and audit but does not delete possibly shared
original bytes. Rollback restrictions are documented under
[migration compatibility](../../DEPLOY.md#migration-compatibility-00290148).

The „Dokumente“ (documents) section is available in property, unit, and person.
For persons, an accessible property is deliberately selected for an upload;
the person list remains cross-property. „Öffnen“ (open) loads the authorized original,
„Archivieren“ (archive) requires a reason. „Archivierte anzeigen“ (show archived) keeps retained files
visible and readable. Read-only users receive no write actions.
The real UI/PDF test case is `scripts/acceptance/t37_attachments_browser.cjs`.

## Email dispatch

T47 introduced this workflow.

Issued dunning notices, finalized BK statements, and person-specifically addressed
meeting invitations offer an explicit email dispatch. The address
comes exclusively from the authorized contact; no freely entered recipients.
In addition to live write, source, and contact export permissions, for bound
financial documents the own scope capability `send` is required (PDF export is
not sufficient). Reading roles cannot trigger a dispatch.

SMTP is disabled until configured; see [SMTP configuration and local UI/PDF acceptance](../../DEPLOY.md#optional-document-smtp-t47-no-deployment-authorization).

Before SMTP, a dispatch attempt is durably stored in the existing append-only audit on the
document, including recipient, message ID, and a reference to the
exact PDF in the document storage. A retry key prevents duplicate
transmission of the same request. The history distinguishes SMTP acceptance, failure,
and unclear outcome; even an attempt left open after a crash is **not**
proof that no dispatch took place. No automatic retry on unclear
outcome. SMTP acceptance is **not proof of delivery or receipt**; deadlines and receipt
must be checked separately. „Versand-PDF öffnen“ (open dispatch PDF) reads the stored bytes with
hash verification and current source/original contact export permissions, without
recalculating finalized documents.

An invitation whose recipients are incomplete (an owner without a postal address, no owner at
the meeting date) keeps its history readable and shows what is missing as a note instead of a
load error; see [Invitation to the owners' meeting](weg.md#invitation-to-the-owners-meeting).

`uv run pytest tests/test_mail_service.py` verifies fake SMTP and domain/permission paths.

## Letter templates and circulars

T48 introduced this workflow.

Under **Briefe** (letters), plain-text templates with `{{mieter.name}}`,
`{{mieter.adresse}}`, `{{objekt.name}}`, `{{objekt.adresse}}`, and `{{datum}}` can be
saved and edited. Explicitly choose property, template, and reference date and
confirm „Jetzt erstellen“ (create now): all tenants current on that day each receive their own
PDF per person, even with multiple leases only once. Unknown
placeholders are rejected, and the form names the refused one at „Betreff“ or „Text“ before it
sends; HTML and scripts remain printed plain text.

Complete property/history and contact export permissions are required;
a hidden recipient blocks the entire issuance. Readers cannot change a
template or create letters. Repeating the same request produces
no duplicates. The history opens stored, hash-verified original bytes;
later template or name changes do not alter them. No automatic
dispatch and no proof of delivery. Tests: `uv run pytest tests/test_letters.py`.
Deployment requirements, rollback restrictions, and UI/PDF acceptance are documented
in the [saved-letter runbook](../../DEPLOY.md#saved-letter-originals-t48-local-head-0132-only).

### Lease contracts and handovers (#37)

In unit detail, each lease offers **Mietvertrag erstellen** (create lease contract),
**Übergabeprotokoll** (handover protocol) and **Vertragsdokumente anzeigen** (show contract
documents). Creation requires a live writing role plus property prepare and original-source
export permissions. Readers can open authorized originals. Ended leases and leases with
finalized statements remain eligible for move-out protocols; existing statements are unchanged.

Contracts and handover protocols render built-in bodies through the shared letter renderer.
They neither select nor create editable letter templates; a circular named **Mietvertrag**
does not affect a contract. General circulars also support the plain-text variables `{{vermieter.name}}`, `{{vermieter.adresse}}`,
`{{einheit.nummer}}`, `{{einheit.lage}}`, `{{einheit.flaeche}}`, `{{vertrag.beginn}}`,
`{{vertrag.ende}}`, `{{vertrag.kaltmiete}}`, `{{vertrag.vorauszahlung}}`, `{{vertrag.mietaufstellung}}`,
`{{vertrag.kaution}}`, `{{vertrag.uebergabe}}` and `{{vertrag.vereinbarungen}}`.
Landlords are prefilled from ownership at the lease start; missing landlord data is visibly
marked for free-text completion. Rent amounts use the shared rate history for the document date,
including a change effective on that day. `vertrag.mietaufstellung` supplies the complete rent
section used by the built-in contract. For an explicit separate rate or a legacy rate with
positive heating, both it and
`vertrag.vorauszahlung` list **Betriebskosten-Vorauszahlung**, **Heizkosten-Vorauszahlung** and
**Monatliche Gesamtmiete** on separate lines: EUR 750 net plus EUR 150 operating and EUR 90
heating produces EUR 990 total. An explicit combined rate shows **Betriebskosten-Vorauszahlung
inkl. Heizkosten** and the total. A legacy rate with zero heating keeps its single-amount text
outside the end-of-tenancy summary. Changed rates carry their reference date. Previously issued
PDFs and request replays retain their stored original bytes.

A contract dated on or after the last tenancy day shows the rent valid on that day and labels it
“Stand DD.MM.YYYY”. The document date still appears in the heading. The summary includes the
total at the end of the tenancy even with no heating advance. For example, a lease that ended
on 28 February at EUR 700 net and EUR 150 operating advance shows EUR 850 in an April contract.
A scheduled increase from 15 March never applied to that tenancy.

To create a historical circular after the tenancy ends, use its last tenancy day as **Stichtag**
and put `{{vertrag.mietaufstellung}}` in the template. **Stichtag** determines both the letter date
and which tenants receive it. The actual creation timestamp is shown separately in the history.
An April **Stichtag** includes only tenants whose leases cover that April date.

Template authors should use `vertrag.mietaufstellung` without adding an “Originalvertrag” label
of their own. The contract dialog accepts a document date, handover date and free-text
agreements. General circulars can also use the new variables, referring to the recipient's
selected lease; when several leases belong to one recipient, only the existing single selected
lease is represented. Handover date and agreements are marked as free text outside contract issuance.

The UI and every contract PDF display **“Vorlage; rechtliche Prüfung erforderlich”**.
This is a starting point: the generated data-driven terms and clearly marked free-text blocks
require checking and completion before use. Ownership does not prove who is legally the landlord.
There is no claim of legal completeness and no electronic signature.

The handover form captures date, move-in/move-out, present parties, one reading for every unit
meter (prefilled from readings on or before the selected date), key types/counts, defects/notes and signature
names. German grouped values such as `1.234,5` are accepted exactly. Unchanged prefills reuse
existing readings without adding duplicates. Changed values store ordinary readings with the source note **“Übergabeprotokoll YYYY-MM-DD”**;
see [meter rules](meters.md). A failed reading or PDF render rolls back the complete submission.
Requests allow up to 500 meter readings and 100 key types with counts from 0 to 1,000.
Parties and signature names accept 4,000 characters each; notes and contract agreements 10,000 each.
A unit without meters produces a protocol without a meter table. A successful save exposes the
original PDF link and refreshes the unit meter panel. Failed saves preserve the form inputs.

Revision 0143 makes the existing template reference nullable for built-in documents; no new
table is used. General circular templates remain in `letter_template`; originals
remain in `letter_document`, linked to the lease, tenant and property. Its existing `body` text
column holds a JSON snapshot of the submitted data and rendered text; protocol meter snapshots
include reused or new reading IDs, numbers, types and exact values. `storage_uri` and `content_sha256`
retain the existing immutable, hash-verified PDF. Contract snapshots additionally retain landlord
source IDs; current export and processing restrictions are rechecked before listing, replay or
download. Retries of an unchanged request return the same original and add no readings.
Tests: `tests/test_letters.py`, `features/lease_documents.feature` and the route isolation sweep.

## DATEV booking batch (Buchungsstapel)

T49 introduced this workflow.

Under **Berichte → DATEV-Export öffnen** (reports → open DATEV export), select property, period, and, where applicable, the
whole-property financial scope. Explicitly specify SKR03 or SKR04, consultant/client number (Berater-/Mandantennummer),
start of fiscal year, general ledger account length, and all account assignments;
there are no prefilled real accounts. Costs are booked per category
against a dedicated clearing account, bank movements against the chosen
payment-type counter-account. Thus the payment of an invoice must not be assigned again
directly as expense. The domain-reviewed accounts must work
**without automatic tax handling**; no VAT splitting or BU keys.

The preview shows individual items and exact totals. The real EXTF download
(header 700, booking batch 13, UTF-8 BOM, semicolon/CRLF) re-checks sources and
export permissions. Changing accounts or sources requires a new preview.
Booked active payments count by value date, confirmed current costs
by invoice date; reversal pairs, superseded costs, and raw bank transactions are not
additionally exported. Zero costs produce no prohibited zero booking.

**Complete current-state output, no differential export:** do not import files
repeatedly or overlapping; after corrections, reconciliation in the
target system is required. A downloaded file is not a successful
DATEV import. No upload or change to original bookings.
The account configuration is entered explicitly per output, not stored
as a global category assignment. Tests:
`uv run pytest tests/test_datev_export.py`.
Deployment details and synthetic Q1 acceptance are documented in the
[DATEV runbook](../../DEPLOY.md#datev-file-export-t49).

## SEPA monthly rent

T50 introduced this workflow.

Under **Zahlungen → SEPA-Lastschrift öffnen** (payments → open SEPA direct debit), explicitly select a running property account and the
authorized MIET financial scope. Capture creditor ID (Gläubiger-ID), name, city/country,
and the existing bank agreement; then register per tenant an actually
signed, externally retained CORE mandate. Explicitly confirm contact IBAN,
signature date, unique reference, FRST/RCUR, and, where applicable, the last use
**submitted to the bank**. A download does not count
as use; rejected/returned collections also belong to the history.
Name/IBAN changes and processing locks block use.

Specify month, collection date, unique message ID, and the
pre-notification actually given (14 days or an expressly agreed shorter period).
The preview uses the existing monthly expected amount (Soll) including rent history,
NK advance payment, and day-accurate partial months. Without a valid mandate, no tenant
is silently omitted. The download re-checks sources/export permissions and
validates **pain.008.001.08** against the unchanged EPC CORE XSD. Non-EEA banks
require explicitly entered BICs; check bank profile and acceptability externally.

**File only, no transmission:** no payment/booking, no automatic switch
FRST→RCUR, and no proof of bank acceptance. Repeated downloads/uploads can
trigger duplicate collections; reconcile IDs and collection processing outside the app.
No predefined real bank data or mandates. Tests: `uv run pytest tests/test_sepa_export.py`.
Deployment requirements, rollback restrictions, and local UI acceptance are documented
in the [SEPA runbook](../../DEPLOY.md#offline-sepa-rent-file-t50-local-head-0133).

## CSV master data import

T51 introduced this workflow.

Under **Objekte → CSV-Stammdaten importieren** (properties → import CSV master data), actually download the CSV template
and fill it as a UTF-8 file (BOM permitted) with semicolons and unchanged columns.
`property`, `unit`, and `person` create new properties, units, and contacts;
`property_key` references a local property key or an authorized
existing property UUID. Areas remain exact decimal values, including `60,25`.
Unknown columns, invalid values, and duplicate CSV record keys are reported with row/field.
No automatically created profiles or leases.

The preview writes nothing. Only after review, explicit approval of the
data scope (if required), and confirmation is the entire import created atomically.
Creating or renaming a unit in **Objekte** or applying a CSV import rejects a number
already used in the same property, including case, whitespace, and Unicode compatibility
variants. The same number can be used in different properties. A duplicate during CSV
apply rolls back the entire import, including any preceding rows.
There are no silent self-approvals. Changes require a new
preview; repeating the same request returns the same IDs, after permission revocation
no partial response. Continue unclear network errors with **Import erneut versuchen** (retry import),
do not duplicate through new requests. Tests: `uv run pytest tests/test_master_import.py`.
Import limits, retained batch metadata, rollback restrictions, and UI/download acceptance
are documented in the [CSV import runbook](../../DEPLOY.md#csv-master-data-import-t51-local-head-0134).
