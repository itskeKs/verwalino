# Bank and payments

Bank accounts, bank-file import and assignment, CSV lists, dunning, and monthly rent figures.

## Missing payments

Opening a missing payment under `/zahlungen/:paymentId` shows exactly
“Zahlung nicht gefunden.”. The detail API retains HTTP 404 with a `detail` string;
a foreign organization's payment returns the same response. The payment list and
detail load handlers display API messages without the “ApiError:” class prefix,
while keeping their existing German sign-in notices and non-API fallbacks.
The [missing-record journey twin](../../features/journeys/missing_weg_objects.feature)
checks the detail error at desktop and phone widths.

## Bank accounts and their IBAN

A bank account of the type „Laufendes Konto“ (`LAUFEND`) is where rent is paid in and what a
dunning notice names as the payment destination, so it needs an IBAN. `POST /api/bank-accounts`
refuses a `LAUFEND` account without an IBAN (absent, `null`, empty or whitespace only) with
422 and a `detail` of `{code, field: "iban", message}`; the form „+ Neues Bankkonto“ shows
the message under the IBAN field, marks the caption „IBAN *“ for this type only and keeps the other
entries. „Rücklage“ (`RUECKLAGE`) and „Kaution“ (`KAUTION`) accounts stay valid without an IBAN.

For every type an IBAN that is sent is stored without leading and trailing whitespace, and one that
is empty or only whitespace is refused on create and on update (`PATCH /api/bank-accounts/{id}`) with
the same 422 shape. An IBAN that is sent must also be a SEPA IBAN with a correct check digit (`app/core/iban.py`, the
check of the SEPA export), otherwise 422 with the code `bank_account_iban_invalid` and the reason; an account saved
before keeps its IBAN until that is changed. The Bezeichnung must not be empty, on create and on update (422
`bank_account_label_missing`, „Bitte geben Sie eine Bezeichnung ein.“).

The update asks the same rule as create, with the type the account has (the type cannot be edited,
so an update never turns an account into a Laufendes Konto): a request that names the IBAN of a
`LAUFEND` account as `null`, empty or whitespace only is refused with the same code
(`bank_account_iban_required`) and the same message, and nothing of that request is saved. The
„Bankkonto bearbeiten“ dialog shows that message as its alert and keeps the entries; the stored IBAN
stays. An IBAN of a `RUECKLAGE` or `KAUTION` account can still be emptied (`null`), and a blank one of
those types is refused as before. The refusal comes before the database guard on bank details, so an
emptied IBAN of a used Laufendes Konto reads „Ein laufendes Konto braucht eine IBAN.“ and not the
409 below. A request that does not name the IBAN is never judged by this rule: accounts saved
before it, with no IBAN or with a whitespace-only one, stay readable and editable (rename, end,
bank name), and an IBAN can still be added to one. Otherwise the update path is unchanged, including
the refusal of a changed IBAN once a payment, a bank transaction or a SEPA creditor or mandate uses
the account.
The organization import applies the rule of the Laufendes Konto to the accounts of an archive with the same function and
refuses an archive that holds one without an IBAN ([organization export](organization-export.md)).
Features: [bank_account_iban.feature](../../features/bank_account_iban.feature).

## Bank transactions and file import

Bank transactions are kept separate from booked payments: amounts are signed
`Decimal` values (credit positive, debit negative), import rows are unique per
account via their import hash. RLS and composite foreign keys bind transaction,
account, and optional payment link to the same organization and the same account.
After booking, this link is also immutable; linked transactions cannot be deleted.

Under „Bankkonten“ (bank accounts), „Umsätze“ (transactions) opens the
account-specific list with status filter and pagination. The filter starts on „Neu“, so a
booked movement leaves the list: when no movement has the chosen status the list says
„Keine Umsätze mit Status Neu.“ (likewise „Zugeordnet“, „Ignoriert“) and offers „Zugeordnete Umsätze
anzeigen“ (under „Neu“) and „Alle Umsätze anzeigen“; „Keine Umsätze vorhanden.“ appears only under
„Alle“.
„Kontoauszug importieren“ (import bank statement) takes write roles through file, preview, and explicit
„Übernehmen“ (commit); after a file change, a new preview is required. CSV,
CAMT-XML, and ZIP can be selected; errors and the actual number of new
transactions are shown. READ_ONLY can read but not import.
The browser review/confirmation flow is [an executable feature](../../features/bank_statement_browser.feature),
run with `make test-browser`; parsing and duplicate imports are covered by
[the API feature](../../features/bank_statement_import.feature).
Choose a transaction's arrow to inspect its „Umsatzakte“ (transaction file).
The selected account, booking and value dates, counterparty and signed amount
stay visible alongside its allocation proposals. On a phone the file replaces
the list. „Zurück zu den Umsätzen“ returns to the same filter and page.
„Weiter“ appears when another page follows. „Zurück“ returns to the previous
page even if the current page failed to load.
For write roles, the file offers „Vorschlag übernehmen“ (accept
suggestion), „Aufteilen“ (split), and „Ignorieren“ (ignore), with the consequence
of each action beside it. Suggestions that
require review open the split dialog; unclear amounts must be explicitly split
completely there. A suggestion shows „Nicht aufgeteilt“ with the amount only while it leaves an
amount open. An ambiguous transaction may remain open. Cancel returns to the
selected transaction without assigning it; a rejection leaves the entered lines
available for correction. The split dialog shows the remaining amount and the full
selected lease label. On success the confirmation names the transaction and the
returned payment amounts and states. The list reloads under the same account
and filter. Under „Zugeordnet“, the file shows the saved assignment and links
to the account's payments, or names the linkage to an existing cost. Read-only
users can inspect these details and have no allocation actions.

In „Neue Zahlung“ the select „Eigentümer“ lists only owners who ever held a unit (an uncorrected ownership
entry of any date) in the property of the chosen account. When the property has none, the form says „Im Objekt
dieses Bankkontos ist kein Eigentum erfasst. Tragen Sie es unter „Objekte“ bei der Einheit ein.“

An owner payment names the unit it pays. When an owner holds more than one unit of a WEG, the payer
decides with the purpose of the transfer which unit a payment is for, so every owner line of the split
dialog and the form „Neue Zahlung“ have a select „Einheit“. It lists the units of the payment's
property that the chosen owner ever held (an uncorrected ownership entry of any date, so a seller may
still pay old arrears) and „Nicht angegeben“; an owner who ever held exactly one unit of the property
has it preselected. Example: the bank line „Bernd Brandt, 60,00 EUR, 02.03.2026, Hausgeld März Whg 2 und
Stellplatz“ is split into two Hausgeld lines for March 2026, 40,00 EUR with „Einheit“ 2 and 20,00 EUR with
„Einheit“ 3. The payments list and the payment page show „Einheit: 2“ and „Einheit: 3“ under the owner.
Without a unit a payment keeps its meaning. The server refuses a unit the payer never held („Der Zahler war
nie Eigentümer dieser Einheit.“), a unit of another property („Die Einheit gehört nicht zum Objekt dieser
Zahlung.“) and a unit on a payment without an owner claim, such as rent or a reserve withdrawal („Für diesen
Zahlungstyp kann keine Einheit angegeben werden.“); nothing of a split is booked then. A booked payment keeps
its unit, and its Storno names the same one. Amounts, direction, type and period are never changed by the
unit; the accounts per unit follow in later parts of #1051.

For a debit, “Aufteilen” opens “Bestehende Kostenposition”. Select an active,
confirmed cost of the bank account's property and choose “Kostenposition zuordnen”.
The picker shows the remaining bank coverage and the original total, with the
remaining amount after this assignment. A −60.00 EUR debit can cover a 60.00 EUR
cost completely, or part of a 120.00 EUR cost; another −60.00 EUR debit then covers
the remainder. The complete bank transaction links to one cost, without creating
a cost or a payment. The transaction becomes “Zugeordnet”; yearly expenses still
count that confirmed cost once. Positive transactions, other properties or
accounting scopes, unconfirmed/superseded costs and excessive coverage are refused.
Later classification of legacy matched records also refuses different cost/bank scopes.
In a one-to-one cost correction, the original bank links and audit history remain
in place. Each successor inherits the assigned amount from earlier versions. For
example, after assigning a −60.00 EUR debit to a 150.00 EUR cost, correcting and
confirming it at 120.00 EUR leaves 60.00 EUR open for another debit. A correction,
draft edit or confirmation below the inherited coverage is refused. “Verwerfen”
is refused for a correction that carries bank coverage. The bank picker uses the remaining amount of the current confirmed version.

When correcting a reviewed allocation, load “Korrekturvorschau” and use
“Bankumsätze übernehmen” to select a new part for each old part that already
has bank coverage. For a 119.00 EUR invoice changing from 59.00 + 60.00 EUR to
19.00 + 40.00 + 60.00 EUR, select the third new part for a debit covering the
old second part. The third part then has nothing open; the first two still
have 19.00 and 40.00 EUR open. The debit remains linked to the original cost.
Each selected successor must cover the sum inherited from its selected
predecessors. If a new debit makes the preview stale, reload it before confirming.

Concurrent assignments serialize and repeating the same cost assignment succeeds
without covering it twice. A failed assignment keeps the selected cost; use
“Kostenpositionen neu laden” to refresh a conflicting remaining amount.

“Zuordnen als” also offers “Zahlung (z. B. Erstattung oder Rücklagenentnahme)” for
the existing tenant-refund and reserve-payout booking paths. Incoming transactions
keep the payment split. Cost matching does not alter bank reconciliation totals,
reserve accounting or the cost original. The bank link and its financial fields
are immutable. A released scoped reserve draft retains its cancellation history
when the debit is reassigned to a cost. Supported organization archives restore
ordinary links and remaining coverage, including links classified on one side only
and retained cancelled drafts. Readable exports record explicit reviewed successor
links; reviewed-document archives still require private provenance to import.
During organization erasure, the matched bank evidence inherits its cost's
retention deadline and keeps counterparty name, IBAN and purpose until it
([retained bank lines](organization-export.md#retained-imported-bank-dependencies));
an unmatched line gains no retention from this feature.

`GET /api/bank-accounts/{id}/transactions` returns the list with optional
`status`, `offset`, `limit` (default 50, maximum 100), and `next_offset`.

The pure CSV parser supports semicolon-separated files in UTF-8 (including BOM) and CP1252
with German date/decimal formats. Required columns are
`Buchungstag`/`Buchungsdatum`, `Wertstellung`/`Valutadatum`, and
`Betrag`/`Betrag (EUR)`/`Betrag (€)`; optional are name (`Name`, `Gegenkonto Name`,
or `Auftraggeber / Begünstigter`), IBAN (`IBAN`/`Gegenkonto IBAN`),
`Verwendungszweck`, and `Währung` (EUR only). No free-form mapping UI.
Additionally verified are legacy DKB checking-account exports and the semicolon schema since 2023:
[published format definition](https://github.com/siddhantgoel/beancount-dkb/blob/6b9266e54bdbf566dfba63c44aa9cc7657144b8b/beancount_dkb/extractors/ec.py).
This is a traceable open-source format example, not an assurance for
every current DKB export variant or a determination of the bank actually used.
For DKB 2023, the counterparty is chosen by incoming/outgoing direction; pending or
contradictory transactions are rejected, old `Tagessaldo` rows are not booked.
Sparkasse CSV-CAMT is recognised by its `Auftragskonto`,
`Beguenstigter/Zahlungspflichtiger`, `Kontonummer/IBAN`, `Waehrung`, and `Info`
headers, alongside the required date and amount columns. This profile also accepts
`TT.MM.JJ` dates, preserves counterparty names and IBANs, requires `Waehrung` to be
`EUR` and `Info` to be „Umsatz gebucht“, and checks every row's `Auftragskonto`
against the selected bank account. Pending, unknown or empty statuses are refused.
The [synthetic acceptance statement](../acceptance/data/sparkasse-2026-01-10.csv)
has 31 transactions; its 800.00 EUR receipt on 07.04.2026 retains Anna Beispiel's
name and IBAN for a lease suggestion. Uploading it again adds no transactions.
Unknown/ambiguous formats and invalid rows abort the entire import
with a clear message; no rounding or silent field truncation.

Import identities are independent of file name, encoding, and column order.
Multiple identical bookings are retained. Without a bank-side
transaction ID, overlapping statements with a differing number of otherwise
identical bookings cannot be distinguished unambiguously; this limit must not
be presented as reliable cross-bank duplicate detection.

For Sparkasse files imported before this profile was supported, manually expanding
the years allowed an import but left the counterparty name and IBAN empty. Those
fields are part of the import identity: importing the original statement now can
create duplicates of those historical rows. Existing hashes are not rewritten and
no retrospective matching is performed. Review earlier imports before uploading
an overlapping statement; duplicate detection applies to repeated imports with
the newly recognised profile.

CAMT.053 is supported for `camt.053.001.02` and `.08` as XML or ZIP,
with the same output as CSV. Only booked EUR transactions; `CRDT` is positive,
`DBIT` negative. For batch bookings, the individual amounts must add up exactly to
the total booking, otherwise nothing is committed. Date and timestamps
are taken as the bank-side booking/value date, counterparties and
multiple unstructured remittance information lines are retained. XML DTDs and
entities, unknown versions, as well as ZIP path traversal, symlinks, encrypted
or nested archives are rejected. ZIPs are processed in memory only:
at most 100 entries, at most 25 MiB unpacked in total, and
100,000 transactions; statements of different accounts must not be merged.
An error in one file discards the entire parser run.

`POST /api/bank-accounts/{id}/imports` accepts the multipart field `file`.
With `dry_run=true` (default), only validation takes place: `count`, `new_count`,
`duplicate_count`, `total_amount`, `new_total_amount`, `date_from`/`date_to`,
and at most 100 `transactions` (`preview_truncated` marks the remainder).
Monetary values are output as exact decimal strings. `dry_run=false` commits
atomically and reports the actual `imported_count`; repeated and parallel
commits produce no duplicate rows. Write roles only, accounts of the same
organization only; known source IBANs must match the stored target IBAN.
Without a source IBAN, no automatic account verification is possible; the target account is
chosen deliberately. Faulty files are rejected entirely (422),
file/request sizes are limited (413). The import does not yet create booked
payments and therefore changes neither the rent balance nor finalized documents.

The pure assignment-suggestion engine uses the existing open items of the tenant ledger (Mietkonto)
and owner account. Gross rent is split into base rent and operating costs
(Nebenkosten, NK), known IBANs of third parties prevent a match. Confidence and review notes remain visible
in the result; ambiguous partial payments receive no invented repayment sequence,
but unallocated amounts for manual review. The engine itself does not book.

`GET /api/bank-transactions` returns transactions of authorized accounts with suggestions,
status defaults to `NEU`, explicitly `ALL` for all states,
optional `bank_account_id`, `offset`, `limit`
(50/maximum 100), as `{items,next_offset}`. Suggestions use the actual
expected/actual (Soll/Ist) figures; Hausgeld (monthly owner contribution) only from a matching finalized economic plan (Wirtschaftsplan),
owner payments for other properties are not included.
`POST /api/bank-transactions/{id}/assign` takes `{lines:[...]}` with payment type,
positive amount to the cent, year/month, and lease or owner.
The total must cover the entire transaction. Account, property, direction, and
value date come exclusively from the locked bank transaction. Payments
are booked and linked atomically; errors also roll back audit and status.
`POST /api/bank-transactions/{id}/ignore` ignores without a payment. Both transitions
apply only to `NEU`; repeated or concurrent attempts return 409. A write role as well as, for
bound accounts, `prepare` and, for booking, `confirm` are required; no
additional `approve` permission. The split dialog selects the lease or
owner of the bank account's property, payment type, and period; the owner list names the units of
an owner by the current ownership entries only, so an entry that was corrected (see
[the WEG guide](weg.md)) does not show a unit twice beside its replacement; totals are checked to the cent
without floating-point arithmetic. API errors remain visible, double clicks
do not create a second booking. „Alle“ (all) also shows assigned/ignored transactions.
The [bank assignment browser feature](../../features/bank_assignment.feature) checks gross rent,
partial payment, ignoring and rent account values after reload (`make test-browser`).
Concurrent assignment conflicts remain covered by API tests.

## Booking the monthly Hausgeld of a finalized plan

On a finalized economic plan that has not been replaced by a correction, **Hausgeld buchen**
opens a form for the Hausgeld that was paid. A unit has one claim a month whoever owns it, and the full amount comes from
one of its owners (#1126). Choose the bank account of the plan's property once, then the **Einheit** and the **Zahler**
(with one owner he is preselected): the form lists every month of the plan period that the payer owes with what the
unit's account still has open for it and the plan's due day as value date. Nothing is ticked at first: tick the months that
were paid (or **Alle offenen Monate auswählen** for the chosen payer), change an amount or a value date where it
differs, and confirm once: all ticked months are created and booked together as
Hausgeld advances (type `HAUSGELD_VORSCHUSS`, naming the unit), or none if a row is refused. Months that the account of the
unit shows paid are shown as „gebucht“ and are not offered again, so repeating
the action cannot book a month twice, whichever co-owner paid it; a month paid in part is offered with the rest; a receipt
without a complete period repays open refunds first and then pays the oldest eligible claim; a reversed (Storno) month is offered again. A month for which a Hausgeld payment that is still a draft, naming the unit or none, exists is shown as „Entwurf“ and is not offered either, when
the payer of the draft owes that month for that unit. Its row reads „Entwurf unter „Zahlungen“ mit Monat buchen oder verwerfen“.
A draft missing either „Periode Jahr“ or „Periode Monat“ holds the month of its value date where its payer owes it.
Once booked, the receipt repays open refunds first and then pays the oldest open claim due by that date. To pay a specific month,
open the draft under „Zahlungen“, enter Monat and Jahr
under „Bearbeiten“ and book it there, or discard it and book the month here. A payer who does not owe the month is refused with „<Name> schuldet das Hausgeld
der Einheit <Nummer> für <Monat> nicht.“; a month whose due date falls in a gap of the ownership history reads „Eigentümer
unbekannt“ and cannot be booked. If a month was booked meanwhile, the refusal
reloads the form with the real state. After an owner
change within the year the owner on a month's due date is its debtor in full: the buyer owes the months from the first one whose due date (the plan's due day, moved past a weekend or a holiday) lies on or after the transfer, and a transfer inside a
month leaves that month to the owner on its due date, nothing is split by days. A booked month carries the plan's reserve instalment of that month into the Rücklagenbuch (83,34 € of the 1.000,00 € of
January for a yearly Hausgeld of 12.000,00 € of which 1.000,00 € are reserve; 83,33 € from May), so the twelve months carry
the yearly reserve to the cent, for each owner; a payment of another amount carries its share by the ratio of the year
([M4](../m4-weg-abrechnung.md#maintenance-reserve-ledger-36), #1156). Single payments and the bank statement
assignment stay as they are. Details: [M4 §2.4a](../m4-weg-abrechnung.md#24a-booking-the-monthly-hausgeld-from-the-finalized-plan-186),
scenarios in [hausgeld_booking.feature](../../features/hausgeld_booking.feature).

## Value date limit

A payment's retention anchor is 31 December of its value date's year plus 8 years, and that has to be a date.
The latest value date is therefore 31.12.9991. Creating or changing a payment with a later one, and booking a draft
that already has one, answers 422 with `{code: "PAYMENT_VALUE_DATE_OUT_OF_RANGE", field: "value_date", message}`
and the German message names the value date („Das Wertstellungsdatum 31.12.9995 ist zu weit entfernt …“). One
function in the payment service decides it for single payments, the bank statement assignment and the Hausgeld
booking, which create and book their rows through it. Nothing is created or booked on a refusal.

## Reversing a booked payment (Stornobuchung)

On a booked payment, **Stornieren (Gegenbuchung)** creates a counter booking: a new booked
payment with the opposite direction, the original's amount, counterparty, accounting period
and value date, linked to the original. The original is never edited; it only points to its
Storno. A Storno cannot itself be reversed; a correction is a new payment.

The Storno is a new booking record, so its retention period counts from its own booking, not
from the old value date: `retention_until` (shown by `GET /api/payments/{id}`) is 31 December of
the year of the later of the original's value date and the Storno's booking day in German time
(`Europe/Berlin`: a Storno booked on 01.01.2027 at 00:30 counts in 2027 although it is still 31.12.2026 in UTC), plus
8 years. A payment dated 15.03.2016 and reversed on 08.11.2026 gives a Storno with value date
2016-03-15 and `retention_until` 2034-12-31; the original keeps 2024-12-31. Until that date the
person's retention, the organization deletion preview and the erasure run keep the Storno and
its tenant or owner, even when the original's own period has expired. Storno rows booked before
this rule keep the date they were stored with; booked rows are not rewritten. The deadline rule
is the project's provisional one (see [ADR-0012](../adr/0012-gdpr-erasure-vs-gobd-retention.md)).

## Payment and cost lists as CSV

Both lists offer **CSV herunterladen** (download CSV) with the same active filters as the
display. Payments support account, lease, tenant, owner,
payment type, period year, and status server-side; costs combine status **and** property.
Both lists, and so their files, come out in a fixed order: two reads of unchanged data list the rows alike.
Payments run newest value date first, then newest booking first; a Storno stands directly below the payment
it reverses, which keeps the pair together. Costs run newest entry first, and newest invoice date first when
only a property is chosen. Rows that tie on every one of these keys end in the order of their ids.
`/api/payments/export.csv` and `/api/cost-entries/export.csv` additionally check
export permissions on all selected sources and scopes, again just before
output. A single non-exportable row prevents the entire file; permitted
partial scopes need no artificial whole-property access.

UTF-8 BOM, semicolon, CRLF, decimal comma, and text formula protection apply as with the
[property annual overview](statements.md#property-annual-overview). Payment files contain
the original amount and a separate signed balance amount. **Listensaldo** (list balance) and **Listensumme Brutto** (list total, gross)
refer exclusively to the displayed rows; depending on the filter, these may
also include drafts, reversal lines, or superseded costs, not a booked account balance.
Summation remains accurate to the cent without JavaScript floating-point arithmetic. Loading,
filter changes, and late responses cannot trigger a stale file.
`scripts/acceptance/t40_csv_exports_browser.cjs` verifies real downloads with
a payment list balance of 650 EUR and a cost gross total of 125 EUR including exclusion cases.

## From an open rent item to a draft

**Offene Posten** lists items of tenancies only, and the page says so: owners' Hausgeld arrears are in
**Mietkonto** under the view „Einheit (Hausgeld)“. Choose the rental accounting scope and dates in **Offene Posten** and select
„Offene Posten laden“. „Zeitraumsaldo“ sums the open amounts in that period,
including rent due later; it reads „Offen 755,40 €“ or, for a credit, „Guthaben 144,60 €“. Use „Zum Mietkonto“ and „Fällig am“ to distinguish
„davon fällig“ from „noch nicht fällig“. Readers can inspect the account.

For a positive balance, writers with preparation access can choose
„Mahnentwurf vorbereiten“. Check
the tenant, property, unit, lease dates, reporting period and accounting scope.
Set „Stichtag“ for the overdue calculation. „Abbrechen“ returns to the filtered
list without creating a draft. „Entwurf anlegen“ saves the draft and opens it.
Read „Hauptforderung (Rückstand)“ and „Verzugszinsen“ separately. Use
„Zurück zu den offenen Posten“ to revisit the original item. The return link
and the selection shown under „Auswahl beim Anlegen“ belong to this browser
history entry and survive a reload. Opening a notice via the notice list
does not reconstruct those inputs. In a selected scope, discarding a draft
requires preparation access. „Mahnung ausgeben“ requires approval access
and makes the notice immutable. Mail transport is separate and does not prove delivery.

## Default interest on dunning notices (Verzugszinsen)

Creating an individual tenant or owner notice opens its saved draft immediately.
The successful creation response commits the draft before the detail request can
start. The draft opens on the first request, and the manager can issue it from there.

If creating a tenant notice fails, **Mahnungen** brings the explanation into
view and keeps the entered values. If an accounting scope is required, select
it and submit the same form again. The refused submission creates no draft.

If an owner has no overdue charges for the selected period and reference date,
**Mahnungen** brings the German explanation into view without manual scrolling
and creates no draft. The property, unit, plan, accounting scope, period and
reference date remain selected. Adjust **Stichtag** and submit again
when the charge is overdue.

An owner notice is made for a unit (#1127): with **Empfängertyp** „Eigentümer“ choose **WEG-Objekt \*** and then
**Einheit \*** (the units of that property; disabled until a property is chosen). The form offers no way to choose a
single owner: the notice demands the unit's overdue months in full and is addressed to all owners of the unit together
(„Bernd Brandt und Carla Brandt“), in the list, on the notice page and in the PDF. A payment of any of the owners settles
the one claim, and issuing a draft that such a payment settled is refused. Creation is refused, with the sentence in the
form, when the owners of the unit changed inside the period („Im gewählten Zeitraum wechselten die Eigentümer der Einheit 2
am 01.07.2026. Bitte wählen Sie einen Zeitraum davor oder danach.“ — make one notice for the period before and one for the
period after) and when the owners of a month are not known („Für 03/2026 sind die Eigentümer der Einheit 2 nicht bekannt.“).
Owners at different postal addresses get the one notice, and its PDF holds one copy of the letter per address (#1134): each copy
is addressed to the owners who live there, shows only that address and names all owners in the salutation, with the same level,
amounts and dates; an owner without a stored address gets a copy addressed by name alone. The PDF you download holds every copy;
the PDF mailed to one owner holds only his. A draft made for one owner before this change cannot be
issued („Dieser Entwurf mahnt einen Eigentümer statt der Einheit. Bitte verwerfen Sie ihn und legen Sie die Mahnung für die
Einheit neu an.“); discard it and make the notice for the unit. See [M4 §2.4c](../m4-weg-abrechnung.md#24c-owner-dunning-per-unit-1127).

A notice for an owner of a WEG or mixed property names its creditor: the PDF shows **Gläubigerin** „Gemeinschaft der
Wohnungseigentümer“ with the name and address of the property, and „vertreten durch“ your organization.
Both are saved when the notice is issued, so renaming the property or the organization later does not change
an issued notice; notices issued before this change, notices to tenants and notices for an owner payment booked
on a rental or single-owner (SEV) property show no such line. See the
[creditor of an owner notice](../m6-zahlungen-mietkonto.md#escalation-levels-m7).

Under **Mahnungen → Mahneinstellungen**, an administrator can set the fees for all three
levels and switch on **Verzugszinsen automatisch berechnen**. Other members see the same
settings read-only. The starting values are 0.00 / 2.50 / 2.50 EUR with interest off.
The fees apply to **tenant** notices only. A notice's fee override still applies when provided.

The fee of an **owner** notice is the one that the owners of its WEG resolved for its level, with the
date of the resolution (#1054). An administrator enters it on the property page of a WEG or mixed
(MISCH) property under **Mahngebühren für Eigentümer**: one amount and one date for each of the three
levels. A held fee applies from the resolution date inclusive, so an earlier Stichtag has the same
effect as a missing fee for that level (0,00 EUR and no resolution). The form refuses a resolution
date after today in Germany and names the affected level. When the fee applies, its line reads
„Mahngebühr (Beschluss vom 12.03.2026)“, also for a held fee of 0,00 EUR.
The fee of another property or level never applies. A later change of a held fee changes no
draft and no issued notice; they keep the amounts they were made with. See
[reminder fees of owner notices](../m6-zahlungen-mietkonto.md#reminder-fees-of-owner-notices-held-per-weg-property-with-the-resolution-date-1054).

New individual drafts and batch previews read the organization policy. When interest is enabled,
the detail and issued PDF show the saved calculation split at published rate changes and
partial payments. A missing published rate prevents draft creation and names the affected
half-year. Existing notices keep their saved amounts. The setting is read when the draft is made: a
draft made while **Verzugszinsen automatisch berechnen** was off holds no interest calculation, switching the setting on
later changes neither that draft nor a notice issued from it, and the next notice made for the same arrears carries the
interest. The **Beträge** card of such a notice shows „Verzugszinsen“ as „nicht berechnet“, never as „0,00 €“, and says
why: „Für diese Mahnung wurden keine Verzugszinsen berechnet. Sie werden nur berechnet, wenn „Verzugszinsen automatisch
berechnen“ unter „Mahneinstellungen“ beim Anlegen des Entwurfs eingeschaltet ist; eine später eingeschaltete Einstellung
ändert eine bestehende Mahnung nicht.“ A draft adds „Sollen Verzugszinsen enthalten sein, löschen Sie diesen Entwurf und
erstellen Sie die Mahnung neu.“, an issued notice „Eine ausgestellte Mahnung ist unveränderbar.“ (it stays as it was
issued, GoBD). The issued PDF of such a notice already carried no interest row and the line „Verzugszinsen sind nicht
enthalten.“. A calculated interest that rounds to zero is still shown as „0,00 €“ beside the „Eingefrorene Zinsberechnung“.
In **Mietkonto**, **Ausgestellte Mahnungen**
lists fees and interest for the selected lease as information separate from the account balance.
The unscoped statement links to **Mahnungen** for historical notices without a verified lease. See the
[interest calculation](../m6-zahlungen-mietkonto.md#default-interest-on-dunning-notices)
and [browser feature](../../features/dunning_interest.feature).

The statutory base-rate table is seeded from the Bundesbank and ends with the last
published half-year. **Every half-year release** (by 1 January and 1 July), compare the
table against the published schedule at
[bundesbank.de](https://www.bundesbank.de/de/bundesbank/organisation/agb-und-regelungen/basiszinssatz-607820)
and confirm the rate in the corresponding Bundesbank press release. Add the new row
in a migration taking the next free revision, citing the source like
`0174_dunning_settings.py`; never estimate an unpublished rate. Until the row lands,
reminders with interest are refused with 409 for the uncovered half-year, and the
**Mahneinstellungen** card shows every member a notice from 60 days before the stored
table ends. Revision 0254 adds 2.02% from 1 January through 30 June 2027.

## Due date of money booked without a year (#1187)

A refund or payout that is booked without a period (an outgoing payment with no year) is a claim of the account: the money
left and nothing assigns it to a month. Owner decision of 2026-12-19: such an item is due on its **value date**, and no day
of the year the notice is made in decides it, so the same account with the same reference date demands the same amount (and
the same interest) on every day of the year, also across New Year.

- **Overdue.** The item is overdue the day after its value date plus the grace days, like a dated obligation. A refund valued
  after the reference date is not demanded; a notice with an earlier reference date, made later, judges it on that date.
- **One item per value date.** A position of an owner or unit account that merges refunds of several days is split: each day
  is an item with its own due date (`due_date` in the frozen item, the value date) and its own interest from the day after
  it; the item stores no year at all (`period_year` null, `is_dated_yearless`), where an item of an earlier notice stores the
  year 0 and the first of January of the year it was made in. The debtors of such a claim are the owners of the unit on its value date, so a refund valued on a day on which the unit
  had no owner is refused like any item of a period whose owners are unknown or changed (422 when the notice is made, 409 at
  issue). The item key (`item_key`) carries the value date for such an item, so a refund counts as demanded
  per day, and two refunds of two days are never one item that the second raises to a higher level. A tenant statement
  groups such bookings by the calendar year of their value date (the bookings of two years are two positions, and those the
  period holds and those it does not are separate).
- **Repayment across years (#1439).** Notices, draft checks and the deadline monitor use the entire lease
  across accounting scopes (#803), or one WEG unit within one scope. A receipt can repay a refund if
  the payer belongs to the refund's debtor group, even if the group has since changed. Assigned
  surplus stays in its own group. Annual statements are unchanged.

  Match refunds by payment type. Assigned payments cover their own positions first. A position
  claims its shortfall if due by the reference date. Net bookings without a year by month key and value
  date. A net payout is a refund due that day. A later refund takes nothing until its value date.

  Count every booked receipt, even one valued after the reference date. A net receipt without a year
  belongs to its value date's year. An assigned overpayment supplies only the excess, in the position's
  year. Rent and lease advances can use money of their own year and type only (#806). This includes
  payments assigned to a year without a month or to a month with no charge in the calculation,
  such as a month before the lease starts or after it ends. These payments never settle a refund.
  WEG unit receipts without a complete period repay yearless refunds of their booked type first,
  then pay eligible instalments and levies in due order. Other types keep their assigned payments. A refund can use net yearless
  receipts and the surplus above a known positive charge of its type, across years and
  month keys, before or after its value date.

  For leases, leave the least possible total open. Pay the oldest claim first, with a position before a refund on
  the same day. Once each share is fixed, give each claim the oldest eligible money in that order,
  preserving the shares of younger claims that need a particular year. Select overdue items by due date
  within the notice period or plan. Interest follows each item's dated payments through the reference
  date. A later payment reduces principal but leaves the interest balance intact through that date.
  With a refund, the notice can name a different item from the account page. Without refunds the
  ordinary allocation and interest are unchanged.

  Examples with all other charges paid and annual interest of 6.27% where shown

  - **Earlier credit (4).** With all 2026 rent paid by assigned payments, a receipt of 100,00 EUR on
    28.12.2026 clears a refund of 100,00 EUR on 10.01.2027.
  - **Year end (6).** December rent of 500,00 EUR arrives on 28.12.2026. A refund of 50,00 EUR on
    20.12.2026 is repaid on 30.12.2026 or 05.01.2027. Either way nothing remains open.
  - **Younger refund (7).** March rent of 500,00 EUR is paid without a year on 03.03.2026. An unpaid
    refund of 100,00 EUR on 15.05.2026 owes 2,39 EUR interest through 01.10.2026. The same holds if
    March receives 400,00 EUR on 03.03.2026 and the last 100,00 EUR on 15.08.2026.
  - **Assigned surplus (8).** A payment of 600,00 EUR assigned to December 2026 covers rent of 500,00 EUR
    and clears the refund of 100,00 EUR on 10.01.2027.
  - **Older refund (9).** A receipt without a year of 500,00 EUR on 05.01.2027 first pays the refund of
    50,00 EUR from 20.12.2026. January rent of 500,00 EUR due 03.01.2027 remains 50,00 EUR short with
    0,14 EUR interest through 10.01.2027.

- **A refund that is paid back stays an item.** A claim that receipts have settled, also on its own day, stays listed with 0,00
  open: a draft that demanded it is refused at issue for its amount (409 `dunning_principal_changed`, the account holds 0,00
  open) and never as a position the account does not hold; it is no item of a new notice and the deadline monitor does not
  count it. The letter's arrears table and the „Rückstandsaufstellung“ of a draft or of a notice issued under this rule name
  such an item „Fällig am DD.MM.YYYY“ in the period column, and the sentences of the refusals „Hausgeldvorschuss (fällig am
  DD.MM.YYYY)“, so two refunds of one type are told apart where a user reads them.
- **No value date, no due date.** A booking that has neither a year nor a value date cannot be dated, and nothing guesses
  it: the notice is refused for it with 422 `dunning_value_date_missing` and the sentence „Die Fälligkeit ist nicht bekannt
  für: Hausgeldvorschuss 50,00 €. Die Buchung hat weder einen Zeitraum noch ein Wertstellungsdatum. Bitte korrigieren Sie
  die Buchung.“ (every such claim named). The deadline monitor (Fristenmonitor) counts that claim as overdue instead of
  refusing: it is a reminder that misses nothing, and one booking never answers 409 for the whole organization. A payment
  always has a value date in the database, so the case arises only for a position read without its dates.
- **Notices already made.** An issued notice is frozen: its items and due dates stay as issued and are never read again, and
  it shows what it showed when it was issued. A notice issued before this rule stored the booking as the year 0 with the first
  of January of the year it was made in as its due date; its letter keeps the period „0“ and its page the „—“, and neither names
  a date, because that day was never booked. Only an item the new rule stored (no year at all, the value date) is named by
  „Fällig am DD.MM.YYYY“. A draft made before this rule stores the year 0 and a date of the clock; issuing it is refused with
  409 `dunning_item_missing` (below) and the draft is made again, never issued with a day nobody booked. A refund that an issued
  notice demanded under the old rule is counted again from level 1 in a new notice (owner decision of 2026-12-19): the year 0
  of its row is another item than the new one (no year at all), also for a refund valued on that very first of January, so the
  new notice inherits neither the level nor the fee of the old demand.

## Issuing a dunning draft

A draft is the notice the manager saw, so issuing checks it against what happened since and refuses a draft that
no longer holds. The draft stays a draft and nothing is recomputed: an issued notice keeps the level, fee and amounts
it was issued with, and a draft that nothing moved is issued exactly as it was drafted. Checks, in this order (all before the
notice is frozen):

1. The level. Issuing counts again how often its items were demanded and refuses a draft whose level moved
   meanwhile: 409 `dunning_level_changed` with a German sentence that names both levels and asks to delete the draft
   and create the notice again.
2. The open principal of a tenant draft, with or without an accounting scope (#973). The lease's account is read
   again as of the draft's own issue date, and the open principal (Soll less Ist, to the cent, one function for the
   draft and for the issue) of every item is compared with that of the open item the account holds now: its Soll
   and its Ist as they are today, not the Soll the draft froze. Any difference, in either direction and whatever
   caused it, refuses the issue: a payment, a refund or a Storno booked after the draft, a rent change, a lease
   that ends, a changed part of a month. 409 `dunning_principal_changed` names the first item, the amount the draft
   demands and the amount open in the account („Die Mahnung stimmt nicht mit dem Mietkonto überein: Sie fordert für
   Kaltmiete 02/2025 500,00 €, im Mietkonto sind dafür 300,00 € offen.“) and asks to delete the draft and create the
   notice again; the new draft demands what is open. The sentence does not say that anything changed since the draft was
   made, because that is not always true (see the part month below). Only
   the open principal is compared: a Soll and an Ist that both moved by the same amount leave the open amount as it
   was, so the draft is issued; a payment that was booked and reversed (Storno) before the issue changes nothing, nor
   does a payment of another lease. A surplus from another month can change the principal under #806. A payment of the same lease counts whichever
   accounting scope's account received it (#803). An item whose due date moved without its open amount changing
   does not refuse the issue when the claim remains in the period, and fees and interest are not read again.
   A draft in an accounting scope stores its period in its scope context; a draft without one stores it in
   `dunning_notice.period_start` and `period_end` (both or neither, start not after end, frozen with the notice
   when it is issued). Creation and issue allocate the whole lease account, then select the claims by due date
   inside that period (#1439). A rent of 700,00 € due on 06.01.2026 is selected by a notice from 01.01. to
   15.01.2026 at 700,00 € and excluded by a notice starting 15.01.2026. A payment of 200,00 € assigned to
   January after the draft leaves 500,00 € open, and the issue is refused with that figure. Assigned payments
   retain their booked keys even when their value dates lie after the draft's reference date. The ordinary
   statement continues to show the day-accurate Soll of a period that cuts a month. A legacy draft that froze
   that part-month amount is refused if the allocated claim now owes a different amount or is outside its period.
   **Only a draft made before the period was stored** (both columns null; nothing is backfilled, because the
   period cannot be derived from the stored rows) selects claims over the complete calendar years of its items.
   When refused, its sentence asks to delete the draft and ends with „Wählen Sie dabei als Zeitraum ganze Monate.“

   Where the read cannot be made, the notice is not issued either, and the refusal says what to do (unknown is
   never zero and never unchanged), told by the structure of the refusal, never by its sentence:

   | Code | When | The sentence asks |
   |---|---|---|
   | `dunning_item_missing` | the account holds no single position for an item (a joint payment of operating and heating advance that merged the heating position, a lease that ends before the item's month, a refund without a year of a draft made before #1187 that stored the year 0 and the first of a year as its due date) | for a new draft, over whole months only when the draft was made before its period was stored |
   | `dunning_scope_required` | an unscoped draft whose read is refused: no assignment gives it a scope | for a new draft |
   | `SCOPE_ACCOUNT_UNCLASSIFIED`, `SCOPE_INPUTS_UNCLASSIFIED` | a scoped draft while an input of the property has no accounting scope | to assign what is named: the account and „Bankkonten“, or „Berechtigungen“ → „Bestand prüfen“; after that the same draft is issued or refused for its amounts |
   | `dunning_payments_unknown` | any other refusal of the read of a scoped draft (an issuer without the read right) | for the open assignments first („Berechtigungen“ → „Bestand prüfen“) |

3. The open principal of an owner draft, with or without an accounting scope (#1065). The owner's account of the
   notice's property is read again and the same `open_principal` is compared with the one the draft demanded, item by
   item. The Hausgeld Soll and due date of an item stay the ones the draft froze. A draft stores its selected plan in its scope
   context (its scoped Hausgeld has its own check, 409 `dunning_hausgeld_moved`) or, without an accounting scope, in
   `dunning_notice.economic_plan_id` (#1439). Other months of that finalized plan supply their Soll for refund allocation,
   so assigned payments contribute only their surplus above a known charge. The plan is also used to weigh credits. A null
   plan on an unscoped draft (including every draft made before revision 0249) reads the account without a plan using its
   frozen Hausgeld items. The stored plan is internal and frozen with an issued notice.
   The owner's booked payments of that property are read again (a Storno or a reversed booking counts
   nothing and a refund counts negative). Only credits for the same unit, debtor group, scope and payment type
   can settle the claim. A credit weighed by an open levy counts against that levy even when its booking
   names another month. The Soll of a special levy is the
   exception: it is read from the unit's live allocations, so that a month with several levies still gives what was
   paid to the levy due first. On one due date, the levy recorded first is settled first. Any difference, in either direction (a payment, a part payment,
   an overpayment, a refund or a Storno after the draft), refuses the issue with 409 `dunning_principal_changed` and a
   sentence that names the item, the amount demanded and the amount open in the account („Die Mahnung stimmt nicht mit
   dem Eigentümerkonto überein: Sie fordert für Hausgeldvorschuss 03/2026 400,00 €, im Eigentümerkonto sind dafür
   300,00 € offen. Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.“); a draft whose item was paid in full
   says „0,00 € offen“, an overpaid one names the negative amount („-50,00 €“). The draft stays a draft; the new draft
   demands what is open, and when nothing is overdue any more, there is none (422). A draft that nothing moved, a payment
   booked and reversed before the issue, and a payment that is not part of the account of the item leave the draft as
   it was. The recheck includes every booked payment, including yearless repayments valued after the draft's
   reference date or outside its period. Only after allocation does the period select claims by due date, including both endpoints.
   A draft in an accounting scope reads the period of its
   scope context; a draft without one stores its period in `period_start` and `period_end` of the notice, the columns of
   a tenant draft without a scope (read by this check alone, shown neither by the API nor in the notice's letter; the
   organization export carries them with the rest of the row) and reads that period. Revision 0228 moved the internal
   key `_dunning_period` that the first version of this check kept in the first frozen item into these columns for every
   open draft; the frozen items of a notice that was issued before it still hold the key, and nothing reads it. Its
   Soll is frozen, so it needs no hint to choose whole months. A draft made before the period was stored has none:
   its items with a year are read over the complete calendar years of those items, and one with an item without a year cannot say which payments it read and
   is refused with `dunning_scope_required`: its sentence says that the draft was made without an Abrechnungskreis, that
   its payments cannot be read safely and that the draft is to be deleted and the notice made anew. The same codes as
   for a tenant draft tell what cannot be read (`dunning_item_missing` for a refund whose booking was reversed,
   `dunning_scope_required` for an unscoped draft whose read is refused or that names no property,
   `dunning_payments_unknown` and the two unclassified-input codes for a scoped draft), with „Eigentümerkonto“ in place
   of „Mietkonto“. The guards of an owner draft's special levies
   (`dunning_levy_moved`) and Hausgeld months (`dunning_hausgeld_moved`) come first, and fees and interest are not read
   again.

The count is the one that made the level (see the [feature status](../feature-status.md)): the issued notices of the
same lease in every accounting scope for a tenant notice, of the same unit for an owner notice (the notices made per owner
before count once per item, the highest count among the owners of the item). Two
drafts made for the same items are both level 1; once the first is issued, the second would be level 2 and is
refused, and the draft made again carries level 2 with its fee. A notice issued for other items, for another lease
or in another WEG changes nothing, and a draft at level 3 stays level 3 whatever is issued after it. The count does
not depend on whether the property's inputs are classified: a draft that exists is refused for a moved level also
while a bank account has no accounting scope. (The paid amounts of a tenant draft cannot be read then, so such a draft
is refused with the sentence that names the account until it is assigned; the paid amounts of an owner draft cannot be
read then either, #1065.) An owner draft of an accounting scope is also checked for its special levies
(409 `dunning_levy_moved`) and its Hausgeld months (409 `dunning_hausgeld_moved`).

## Dunning run with selected drafts

T53 introduced this workflow.

Under **Offene Posten → Mahnlauf öffnen** (open items → open dunning run), explicitly choose period, reference date, minimum arrears,
and, where applicable, the MIET prepare scope. The preview
writes nothing and contains leases with a principal claim **greater than** the threshold.
Rent history, booked payments, and dunning levels come from the same tenant ledger/
dunning path as for individual drafts. Selection and displayed total must be confirmed;
only drafts are created, no issuance, PDFs, or emails.

Sources changed in the meantime require a new preview (409). If the network response is
unclear, the same job is kept for a manual retry;
its original IDs are returned under renewed complete prepare/source checks,
not recalculated or duplicated. Old issued letters remain
unchanged. [The dunning batch browser feature](../../features/dunning_batch.feature) verifies three
arrears of 850 EUR each and three drafts totaling 2,568.69 EUR with interest enabled, including
mobile cancellation and reload (`make test-browser`). Source immutability remains covered by API tests.

## Monthly rent KPIs

T52 introduced this workflow.

In the dashboard under **Mietkennzahlen** (rent KPIs), select property, rent month/year, and, where applicable, the
complete MIET accounting scope. Expected (Soll) covers base rent and
advance payments for operating costs including rent history and partial months. Actual (Ist) counts
active booked KALTMIETE/NK payments by assigned rent month, not by
value date; payouts are deducted. Unassigned payments are
reported separately, not silently added to a month.

Arrears are positive net balances per lease from lease start until the end of the
chosen month; credit balances of another lease do not offset them.
Vacancy values today's unit inventory at the end of the chosen month, not
a versioned historical property inventory. Missing permissions, incomplete
history coverage, or incoherent bookings produce errors instead of false zeros.
The overview changes no bookings or leases. Mandatory check:
`uv run pytest tests/test_dashboard_kpis.py`; see the
[local UI acceptance procedure](../../DEPLOY.md#monthly-dashboard-rent-kpis-t52).


## Rent due dates and holiday coverage

Rent and advances use the third
working day under [§ 556b(1) BGB](https://www.gesetze-im-internet.de/bgb/__556b.html).
Saturday does not count ([BGH VIII ZR 129/09](https://juris.bundesgerichtshof.de/cgi-bin/rechtsprechung/document.py?Art=pm&Blank=1&Datum=2010-7&Gericht=bgh&file=dokument.pdf&linked=urt&nr=52857)).
Set **Bundesland** in the property's creation/edit form. Empty means nationwide
holidays; existing properties keep this empty state until explicitly edited.
A saved change affects newly derived charges, never frozen issued notices/PDFs.
WEG dues, one-off claims, rates and arrears aggregation retain their existing rules.
The same due date applies to a combined advance and to separate operating and heating advances.

For April 2026, the counted days are 1, 2 and 7 April. Good Friday (3 April),
Easter Monday (6 April) and the weekend are excluded. Payment in full on 7 April
produces no reminder or interest. A 100 EUR shortfall is due on 7 April and
accrues interest from 8 April (0.02 EUR on that day at a 1.27% base rate plus 5 percentage points).
Day-exact initial-month amounts stay unchanged. Count the three working days
inclusively from the later of month start and lease start, even when the deadline
falls in the next month or year. A lease starting Saturday, 11 April 2026 has
counted days 13, 14 and 15 April; no reminder or interest is due through 15 April.
Clipping a report to mid-month or changing the rent does not restart the count.

The small pure calendar uses fixed and Gregorian Easter dates, without a new
holiday dependency. Nationwide: New Year, Good Friday, Easter Monday, 1 May,
Ascension, Whit Monday, 3 October and both Christmas days. Statewide additions:

| Holiday | States |
| --- | --- |
| 6 January | Baden-Württemberg, Bavaria, Saxony-Anhalt |
| Corpus Christi | Baden-Württemberg, Bavaria, Hesse, North Rhine-Westphalia, Rhineland-Palatinate, Saarland |
| Assumption (15 August) | Saarland |
| Reformation (31 October) | Brandenburg, Mecklenburg-Vorpommern, Saxony, Saxony-Anhalt, Thuringia; Bremen, Hamburg, Lower Saxony and Schleswig-Holstein from 2018 |
| All Saints (1 November) | Baden-Württemberg, Bavaria, North Rhine-Westphalia, Rhineland-Palatinate, Saarland |
| Easter Sunday and Whit Sunday (already excluded as Sundays for rent) | Brandenburg |
| Repentance Day | Saxony; Wednesday before 23 November |
| Women's Day (8 March) | Berlin from 2019; Mecklenburg-Vorpommern from 2023 |
| Children's Day (20 September) | Thuringia from 2019 |

Sources: [official state overview](https://www.hamburg.de/resource/blob/134374/7a4a9de67fd46caec0947c11bf23316d/bsb-feiertage-data.pdf),
[Bavarian FTG Art. 1](https://www.gesetze-bayern.de/Content/Document/BayFTG-1),
[Lower Saxony's dated Reformation rule](https://www.mi.niedersachsen.de/themen/allgemeine_angelegenheiten_inneren/feiertagsrecht/feiertagsrecht-60368.html),
[Women's Day introductions](https://www.deutsche-rentenversicherung.de/DRV/DE/Ueber-uns-und-Presse/Presse/Meldungen/2024/240306_frauentag_feiertag_frei?nn=6a097debca84ce5471c1aa2d),
[Thuringian parliament, 28 February 2019](https://parldok.thueringer-landtag.de/ParlDok/dokument/70291/140_plenarsitzung.pdf).
Reformation introductions are also recorded by the
[Bremen legislature](https://www.transparenz.bremen.de/metainformationen/gesetz-ueber-die-sonn-gedenk-und-feiertage-vom-12-november-1954-145882?template=20_gp_ifg_meta_detail_d),
[Hamburg parliament](https://www.buergerschaft-hh.de/parldok/dokument/64307/bilanz_der_freien_museumsoeffnung_fuer_alle_am_tag_der_reformation.pdf)
and [Lower Saxony's government announcement covering Schleswig-Holstein](https://www.stk.niedersachsen.de/startseite/presseinformationen/landesregierung-schlaegt-reformationstag-als-neuen-feiertag-vor-164249.html).
Saxony's holiday list is in [SächsSFG](https://revosax.sachsen.de/vorschrift/3997).
The calendar also includes [nationwide Reformation Day in 2017](https://www.mi.niedersachsen.de/startseite/aktuelles/presseinformationen/reformationstag-ist-im-jahr-2017-ein-arbeitsfreier-gesetzlicher-feiertag--148206.html)
and Berlin's [one-off 8 May in 2020/2025 and 17 June 2028](https://www.berlin.de/aktuelles/9188766-958090-einmaliger-feiertag-am-8-mai-2025.html).
This is the modern statewide calendar with those dated changes, not an archive
of historical legislation before 1995. Municipality-only holidays (Augsburg's
Peace Festival, Bavarian Assumption, local Corpus Christi in Saxony/Thuringia)
cannot be inferred from a state and are excluded. No municipality is guessed
from an address; contracts requiring additional local review remain outside
this calendar's coverage.
