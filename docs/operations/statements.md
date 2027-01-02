# Statements

This page covers heating calculation and BK integration (T45/T46), annual property
figures (T39), BK batch drafts (T27), advance-payment proposals (T28), and prior-year
economic plan proposals (T54).

## Commercial preallocation in a tenant statement

For a property with a commercial unit, open a draft and use “Vorwegabzug Gewerbe”
on the relevant cost position. Select “Prozent” or “Festbetrag”, enter the value
and a reason, then choose “Berechnen”. The rule is shared with every tenant
statement using that cost position; calculate other drafts again to refresh
their displayed results. “Vorschau” does not save changes. Selecting
“Kein Vorwegabzug” and calculating removes an unfinalized rule.

A 60 m² shop and 75/65 m² flats share EUR 1,200 waste as EUR 360 / 450 / 390
without a rule. With 50% and “Gastronomie, Restmüll 2 × 1.100 l”, they pay
EUR 600 / 321.43 / 278.57. Statements/PDFs show the actual commercial amount,
reason and group distribution amount. The manager assesses the extra burden;
the application does not infer it. Direct per-unit amounts and internal
HeizkostenV positions do not offer this combination. After the first affected
statement is finalized, the shared rule cannot be changed or removed.

## A tenant statement draft that cannot be calculated or finalized

„Berechnen“, „Vorschau“ and „Finalisieren“ of a draft answer a refusal in a red alert
directly above the three buttons, not at the top of the page. The usual cause is a bank
account of the property without an Abrechnungskreis: the alert names the account and the way
out, and the draft stays a draft ([Bank accounts without an Abrechnungskreis](accounting-scope-setup.md#bank-accounts-without-an-abrechnungskreis)).
When the meter basis cannot be loaded (for example for the same reason), the three buttons are
disabled and the same alert gives the reason with „Zählerbasis erneut laden“, whether or not
„Strukturierte Eingaben“ is open. Once the cause is removed the next click goes through.
When a manual cost position has no amounts entered, the alert names the position and asks for
the amounts of the relevant units under „Strukturierte Eingaben“. The button „Strukturierte Eingaben anzeigen“ appears only
when the draft has something to enter there.

„Datengrundlage speichern“ of a draft without an advance payment names what is missing („Die Betriebskosten-Vorauszahlung
fehlt. …“, „Die Heizkosten-Vorauszahlung fehlt. …“ or both) and points at „Ändern“; 0,00 is a valid entry.

## Correcting several tenant statements together

When tenants change on 1 July 2025, a manual amount of 100,00 € for the flat gives the
first tenant 49,59 € and the second 50,41 €. If the cost falls to 80,00 €, either individual
correction would leave more than 80,00 € charged. Use the joint action for both statements.

For a property with accounting scopes, the joint action requires preparation and approval
rights in the same scope. For an external charge, check the occupancy dates beside the amount.
In a correction draft, when the manual amount conflicts with an amount in another finalized statement
for the same unit and service period, the alert names the previous amount. For the same cost version,
enter that amount. If the other finalized statement still uses an earlier cost version, the alert directs you
to correct both statements together. When a pending correction conflicts and the version in its
finalized original cannot be identified, the alert gives both options in conditional wording.

1. Confirm the corrected cost. Create a correction from each finalized statement. When the
   first draft links to the other statement for the same manual amount, follow that link to
   prepare its correction. The original remains effective until its replacement is finalized.
   Save the advances and confirm the financial inputs for each draft. Only manual amounts
   and external charges can be changed in the joint dialog.
2. Open one correction and choose „Korrekturen gemeinsam finalisieren“. The list includes
   up to ten corrections in the same property and mandate connected through saved manual or
   external cost inputs. The dialog reports when there are more. Use „Entfernen“ to exclude
   drafts and „Rückgängig“ to restore them with their edits. Check the selection again after a change.
   The server verifies that the final selection of 2 to 10 drafts belongs to one
   accounting scope and is connected by shared confirmed cost chains.
3. Enter „80,00“ for „Manueller Betrag“ in both rows. Every billable manual or external position
   needs a member amount. For „Externe Abrechnung“, an amount assigned to a previous tenant
   of the same unit does not count for the current tenant. Enter „0,00“ explicitly for a zero charge. The saved amounts of other
   units are retained. Choose „Gemeinsam prüfen“. Compare the previous and proposed costs and balances.
   The new charges are 39,67 € and 40,33 €. Advances still reduce each tenant's balance.
4. Choose „Gemeinsam finalisieren“. Open each result via „Abrechnung öffnen“. Both originals
   remain readable. A refusal leaves all drafts unchanged. If the preview has expired or you
   edit an amount, check the figures again before confirming.

## Deleting a tenant statement draft

„Entwurf löschen“ on the detail page of a draft, beside „Finalisieren“, deletes a wrong draft for good
(#556). A confirmation names the tenant, the unit and the period. The owner decided on 2026-11-13: a
draft is not booked evidence, so it is deleted outright and leaves nothing but one audit entry
(`settlement.draft.deleted` with run type, property, lease and period). The statement list opens with
„Der Entwurf für <Mieter>, <Einheit>, <Zeitraum> wurde gelöscht.“ above the table. The period of the
deleted draft can be started again at once and no other statement changes; advance figures read from
payments (`DERIVED`) were columns of the draft and go with it, while the payments and the credits a
finalized statement froze stay as they are. A second delete of the same draft (double click, second
tab) finds nothing: the API answers 404 like for an unknown id, and the page says that the draft was
already deleted.

A draft can be deleted also when its „Datengrundlage“ was confirmed, when it was calculated, and when it
sits in an Abrechnungskreis (owner decision of 2026-11-30, migration 0224). The confirmation, the
computed lines and the assignment to the Abrechnungskreis are working data of the draft, not booked
evidence: they go with it, and a draft that was recalculated several times loses every receipt of
those calculations. After the deletion no row of any table mentions the draft any more but the audit log:
the earlier audit entries of the draft (created, confirmed, calculated) stay, as an audit entry is
never rewritten, and the deletion adds its own.

`DELETE /api/settlements/{run_id}` answers an empty 204. Only a draft of this kind can be deleted. The
detail response of a draft carries `delete_restriction` (absent when nothing stops the deletion) and a
refused delete answers 409 with the same structured code and German sentence; the page shows it instead
of the button:

| Code | Draft is … | Why it stays |
|---|---|---|
| `SETTLEMENT_DELETE_NOT_DRAFT` | finalized or replaced | a finalized statement changes only by a correction run |
| `SETTLEMENT_DELETE_CORRECTION` | the draft of a correction run | the finalized statement it replaces points to it |
| `SETTLEMENT_DELETE_SOURCE_ACCESS_REQUIRED` | confirmed or calculated, in an organization with strict source security (mode other than `PREPARATION`), for a member without the complete financial source authority of the property | the guards of the confirmation and of a result ask for it; the sentence is the one of the WEG deletion |
| `SETTLEMENT_DELETE_HAS_PAYMENT` | named by a payment (`payment.settlement_run_id`, draft or booked) | a payment is its own record; a booked one is never changed or deleted. The link is meant for finalized statements (a Nachzahlung or Guthaben booked against one), but the payment form accepts a draft as well; a draft payment can be freed from the link before the statement draft is deleted |
| `SETTLEMENT_DELETE_ALLOCATION_CORRECTION` | named as affected by the receipt of an allocation correction | that receipt (`allocation_correction_impact`) is retained evidence of another procedure |

The rule is one database function, `tenant_draft_delete_reason` (revision 0224), which the row trigger of
every `settlement_run` DELETE asks (the branch for `BK_MIETER` in `guard_weg_draft_delete`, the trigger
of the WEG draft deletion) and which `SettlementService.discard_restriction` reads for the route and for
the detail response. It sees rows that row security hides from the session (a payment of another
Abrechnungskreis). The application deletes the computed lines first (`SettlementLineRepository.delete_for_run`,
as before: the line guard cannot run inside a definer function); the trigger removes the rest of the draft's
working data itself, children before parents, and the run follows. The database therefore refuses a draft that
something retained references even when the application rule says nothing (SQLSTATE 23514 with the lower-case
code as constraint name), and a run that still has lines (foreign key). What goes and what the guard of each
table permits:

| Table | Goes with the draft | Guard |
|---|---|---|
| `settlement_line` | its computed lines, deleted by the application first | free while the run is a draft (`trg_settlement_line_immutability`); the foreign key refuses a run that still has some |
| `coverage_declaration` | the confirmations of the data basis | append-only by privileges: the runtime role has no DELETE; the trigger deletes as the owner |
| `financial_computation_receipt`, `financial_computation_attestation` | the receipts of its calculations and their attestations | `protect_scope_evidence` lets a DELETE pass only nested in that trigger (trigger depth above one), for the run named by the transaction-local marker `app.discarding_settlement_run`, while the run is a deletable tenant draft |
| `accounting_scope_binding` | the assignment to the Abrechnungskreis (the Abrechnungskreis, its grants and the other statements in it stay) | the same rule |
| `payment`, `allocation_correction_impact` | nothing: they keep the draft | the reasons above |

Every other DELETE and every UPDATE of these tables is refused as before, for a draft that stays, for a
finalized or replaced statement and for the draft of a correction run; the original of a correction
keeps its `superseded_by_id`. A test lists every table with a foreign key to `settlement_run` from the
catalog and fails when one is added that the deletion neither removes nor consciously keeps. The
right is the one for editing a draft: the role OWNER_ADMIN or CLERK and, for a draft in an
Abrechnungskreis, the grant `prepare` for it. A run of another organization and a WEG run answer 404 on
this route. The WEG annual statement and asset report have their own deletion
([WEG](../m4-weg-abrechnung.md#empty-weg-draft-deletion-199)).

## Objection notice in the tenant PDF

The PDF of a finalized operating cost statement for a flat (unit usage “Wohnung”) ends with
the Hinweis on the objection period of § 556 Abs. 3 BGB, in the wording the owner decided
(#625):

„Hinweis: Einwendungen gegen diese Abrechnung sind dem Vermieter spätestens bis zum Ablauf
des zwölften Monats nach Zugang dieser Abrechnung mitzuteilen. Nach Ablauf dieser Frist können
Einwendungen nicht mehr geltend gemacht werden, es sei denn, die verspätete Geltendmachung ist
nicht zu vertreten (§ 556 Abs. 3 Satz 5 und 6 BGB).“

§ 556 BGB covers residential leases, so the statements of commercial units, parking spaces and
other units carry no such Hinweis. The usage is read from the unit frozen in the statement's
snapshot, never from the live unit; a snapshot that does not name its addressee unit prints no
Hinweis. The PDF is rendered from the snapshot on every download, so a statement finalized
before this wording shows it from the next download on, with unchanged amounts and snapshot
checksum; a PDF that was already sent by e-mail stays as sent, because the dispatch history
opens the retained file.

## HeizkostenV calculation engine

`app.engine.heizkosten.calculate_heating_costs(pools, context=...)` distributes
separately defined heating and hot-water cost pools. Inputs/results are
frozen dataclasses from `engine/types.py`; all amounts, shares, and measured quantities
are Decimal. Consumption share 50–70%, base share 30–50%; in the explicitly
specified §7 special-building case, 70% consumption is mandatory. Heating base costs
use the specified area/heated area/volume, hot-water base costs
only residential/usable area. The existing largest-remainder function first splits
base/consumption costs and then each subtotal, to the cent, across stable UUIDs.

`consumption_recorded=False` explicitly marks a settlement that is not
consumption-based: the pool is distributed by the specified base basis,
in the context `TENANT` the full affected cost share per user is
reduced by 15% (cent rounding HALF_UP). The reduction and the remaining amount are reported
separately; no reduction amount is redistributed to other users or hot-water pools.
In the explicit context `WEG_OWNER`, this tenant reduction does not apply.
Individual missing values, NaN/Infinity/floats, negative costs/quantities, duplicate
units/pools, or unworkable zero bases are rejected loudly.

Primary sources: [§7](https://www.gesetze-im-internet.de/heizkostenv/__7.html),
[§8](https://www.gesetze-im-internet.de/heizkostenv/__8.html),
[§9](https://www.gesetze-im-internet.de/heizkostenv/__9.html), and
[§12 HeizkostenV](https://www.gesetze-im-internet.de/heizkostenv/__12.html).
The cost allocation between connected systems and exception prerequisites are
specified as inputs, not derived from assumed fuels/temperatures;
no §9a estimate and no additional 3% criteria. T45 is the pure
engine; T46 now connects it with operating costs (Betriebskosten, BK), separate meter sources, and the PDF.

In the operating cost statement (Betriebskostenabrechnung, BK-Abrechnung), „Intern nach HeizkostenV abrechnen“ (settle internally under HeizkostenV)
can be deliberately activated per confirmed heating/hot-water item. Without activation, the external
metering-service statement remains unchanged. Consumption share, §7 special case, base basis, and
meter type are entered explicitly; automatic and manual quantities remain
separate from cold water/other consumption keys. All participating units,
tenant changes, and vacancy periods are visible. Base costs are distributed by
area/volume × days. Allocation always uses the full property-period pool and
building consumption, before selecting a lease's clipped statement. Exact interim
readings ([§9b](https://www.gesetze-im-internet.de/heizkostenv/__9b.html)) split only
the changed unit's consumption-dependent share; other units need no reading at that
change date. Declared manual quantities remain supported (at most six decimal places).
Missing interim heat readings split known unit-period consumption by the fixed
[degree-day table](../m3-abrechnungs-engine.md#51-principle-values-come-in-the-engine-only-distributesadopts):
June–August share 40 per mille over 92 days; other months retain their published
weights, including December 160. Hot water and basic costs always split by days.
For a 1 July 2026 change without an interim reading, EUR 2,000 heating consumption
costs split EUR 1,166.09 / EUR 833.91; EUR 400 hot-water consumption costs split
EUR 198.36 / EUR 201.64. Suggestions and PDF notes name “Aufteilung nach
Gradtagszahlen (§ 9b HeizkostenV)” with the exact weights. Finalization freezes
the method and shares; older final statements keep their stored amounts and notes.
Missing period consumption still
returns 422 and is never replaced with zero or estimated building consumption.
For a 10,000-euro pool, 70% consumption, two equally sized units each using 1,000,
and A/B using 600/400 in the first unit, the statements are 3,221.92 / 1,778.08 /
5,000.00 euros. Successive leases plus vacancy retain the unit/property totals to the
cent. Adjacent free windows select cumulative cents from the balanced occupant cells.
The period share of a cost source spanning multiple periods is allocated to the cent in advance;
for partial allocation, the confirmed tenant amount remains authoritative. Vacancy bears the
gross owner share without tenant reduction. Missing/ambiguous values return 422.

Calculating saves the input intent in the existing draft snapshot; reload
restores it. Without a request body, saved inputs are reused,
an explicitly empty request deletes them. Preview saves nothing. Automatic
readings are resolved fresh until finalization; afterwards the configuration,
measurement vouchers, and separate base/consumption/reduction amounts are immutable in the snapshot.
The PDF opened in the UI reads only this frozen calculation path.
No §9 cost separation, §9a estimate, or legal certification is claimed.
Deployment constraints are documented under the
[deployment boundary](../../DEPLOY.md#deployment-boundary-and-accepted-head).
`uv run pytest tests/test_m3_settlement.py -k heiz` verifies the backend path;
`scripts/acceptance/t46_heizkosten_browser.cjs` verifies the real UI and PDF contents.

## Property annual overview

`GET /api/reports/property-year?property_id=…&year=2026&accounting_scope_id=…`
returns income per payment type, expenses per category/allocation flag, and
balance as exact two-decimal money strings. The basis is active booked
payments by value date (`IN` positive, `OUT` negative within the same type) and
active confirmed gross costs by invoice date. Drafts, reversal chains,
superseded costs, and merely imported bank transactions do not count.

The date basis and a domain note are included in the response. Security deposit and other
payment types remain separately visible. Deposits never increase income or balance.
Reserve payouts (`RUECKLAGENENTNAHME`) are pass-through as well: the repair they
finance is already a cost, so they never reduce income or balance, also for WEG.
`NACHZAHLUNG` is tenant backpayment income. House-money advances, reserve shares and
owner special payments count as income only for WEG, not MIET, SEV or MISCH.
The same mapping rule controls headline, reconciliation and both CSV exports. `TEILWEISE_PRUEFEN` remains its own flag. This is a
verifiable basis, not a complete Anlage V or tax return.

The **Anlage V** panel under **Berichte** maps this per-property year overview to
form detail lines via `GET /api/reports/property-year/anlage-v`.
`GET /api/reports/property-year/anlage-v.csv` exports the mapping as CSV. Both use
the same property, year and optional accounting scope. This is a
"Zuordnungshilfe, keine Steuerberatung"; "Zeilennummern je Formularjahr prüfen"
(check line numbers for each form year). The mapping ignores the Umlagefähigkeit
split and maps tenant `NACHZAHLUNG` to "Umlagen". Deposits and reserve payouts remain
visible under "Nicht zugeordnet" with their original amounts but contribute zero to the
reconciliation totals. The same applies to owner receipts, which count as income only
for WEG, where no Anlage V is offered. Thus mapped plus counted unassigned amounts
equals the overview income. The overview CSV marks non-income rows as "Durchlaufend".

Anlage V is the tax form of an owner who lets a unit, not of the community, so the
panel is shown for MIET and MISCH properties only. The overview of a WEG property keeps
its income and expense tables and its CSV and shows no Anlage V panel; both Anlage V
endpoints answer 422 „Die Anlage V ist das Steuerformular eines Eigentümers, der seine
Einheit vermietet, nicht der Gemeinschaft. Für ein WEG-Objekt wird sie nicht angeboten.“
once the report itself is admitted, so a property the caller may not read stays a 404.
An Anlage V per owner share is deferred to the owner portal.

The report requires full read/source permissions and, where applicable, an
explicit homeowners' association (WEG)/MIET accounting scope covering the entire property and year. Missing
classification or partial access is not output as a complete zero report.

Under **Berichte** (reports) (`/berichte`), property, calendar year, and, where applicable,
scope are chosen deliberately. „Übersicht anzeigen“ (show overview) shows the original groups and
server totals; changing the selection discards old results. „CSV herunterladen“ (download CSV)
uses the same filters, additionally requires export permissions on scope and sources,
and delivers UTF-8 with BOM, semicolon, CRLF, and decimal comma. Texts that look like
formulas are neutralized, negative money values remain numeric. Errors leave
the inputs and the existing report intact. Historical unknown
payment types remain distinguishable by their original code.
`scripts/acceptance/t39_property_year_report_browser.cjs` verifies real UI bookings,
confirmed vouchers, and the actual download: 800 − 125 = 675 EUR.

## BK batch run

Under „Abrechnungen“ (settlements), „BK-Sammellauf“ (BK batch run) creates the missing drafts for the overlapping leases after a deliberate property, period, and
scope selection.
`POST /api/settlements/batch` takes `property_id`, `period_start`, `period_end`,
and optionally `accounting_scope_id`; the response contains `created` and `skipped`
(with lease/run ID). Existing active BK runs for the same lease, period,
and scope are skipped unchanged, even if already finalized. A finalized legacy
run covering the lease's clipped span is also skipped, with a German `reason` in
the skipped item. A wider legacy draft covering that clipped span causes an overlap
error; only finalized covering runs receive this skip. Partial overlaps retain the structured conflict; single creation
keeps its overlap 409.
The shared financial lock prevents duplicate parallel batch runs; errors
roll back all new drafts and audit rows. Org, source, and
scope permissions also apply for an empty result; partial scopes restrict the units.
Nothing is calculated or finalized: actual advance payments remain
unknown (`null`) until determined via the existing flow.
`scripts/acceptance/t27_settlement_batch_browser.cjs` verifies three UI leases,
three drafts, and the identical repeat without new runs.

## Proposing future NK advance payment

An active finalized BK statement shows the suggestion from its frozen
tenant cost share per settled month. Whole calendar months count as one,
partial months by occupied days; the calendar ratio remains exact until the final
commercial cent rounding. Current costs, credit/arrears, and paid
advance payments do not replace this basis. Missing historical inputs lead
to an error instead of an invented rate.
`GET /api/settlements/{id}/advance-proposal` returns costs, monthly basis, and amount
as decimal strings. „Übernehmen ab“ (apply from) and „Vorauszahlung übernehmen“ (apply advance payment) send exclusively `valid_from` via POST
to the same URL. The adoption uses the existing
[rent changes with effective date](tenancies-and-rent.md#rent-changes-with-effective-date)
workflow: a full rent history row with the base rent valid on the effective date and the new
advance payment, without overwriting the lease. Duplicate effective dates return 409;
write, source, and scope permissions apply, the history is saved before HTTP 201.
Finalized snapshots, booked payments, and the actual amounts (Ist) remain unchanged.
`scripts/acceptance/t28_advance_proposal_browser.cjs` verifies 1,200 EUR / 12 = 100 EUR
and the tenant ledger 2027 after explicit adoption: 700/100 instead of 700/150.

## Manual economic plan drafts

When a new draft opens under **Wirtschaftspläne**, “Rücklagenzuführung (Jahr)”
starts with the reserve in the summary. If the reserve is zero, leave the
prefilled value in place, enter the planned costs, confirm the data basis and
choose “Berechnen”. The reserve accepts a nonnegative EUR amount with up to two
decimal places, using a comma or dot as the decimal separator. If the reserve
is blank or invalid, enter a valid amount (zero is allowed) and retry. The form
keeps the entered costs.

## Correcting a finalized economic plan

A finalized plan is never edited. Open it under **Wirtschaftspläne** and choose „Korrektur erstellen“: the correction
is a draft that starts with every position of the plan it corrects, with the same amounts in the same order, and the
reserve contribution of that plan. Change what was wrong (an amount, a position added or removed), confirm the data
basis again under „Datengrundlage bestätigen“ (the confirmation of the corrected plan does not carry over), then
„Berechnen“ and „Finalisieren“. The Hausgeld-Vorschüsse of the draft are those of the plan it corrects until it is
calculated again; „Berechnen“ and „Finalisieren“ calculate them from the positions and the current owners. The corrected
plan replaces the old one, which stays as it was, with its figures, its PDF and the Hausgeld Soll it charged, and is
marked „Ersetzt durch Korrektur“. Example: positions of 1.200,00 €, 800,00 € and 500,00 € (2.500,00 €); the first
corrected to 1.250,00 € gives a plan of 2.550,00 €, and the old plan still shows 2.500,00 €.

## Economic plan from prior-year actuals

In calculated and finalized plans, **Hausgeld-Vorschüsse je Eigentümer** identifies
the unit beneath each owner's name using its current number and location. An owner
with several units keeps one row per unit and the existing annual/monthly amounts.
These labels come from the current unit lookup, not the finalized snapshot. If the
current number or lookup is unavailable, the row explicitly says that its label is
unavailable and shows the stored unit ID; a row without a unit reference says
`Einheit nicht zugeordnet`. Lookup failure does not hide the stored plan amounts.
At 360 px, scroll the table within its card to reach the monetary columns.

T54 introduced this workflow.

Above „Plan aus Vorjahr anlegen“, the preview links matching plans for the target
period and „Neuer Plan (Vorbereitungskreis)“. You can still create a draft. To change
a finalized plan, open its link and choose „Korrektur erstellen“.

Under **Wirtschaftspläne → Plan aus Vorjahres-Ist** (economic plans → plan from prior-year actuals), select property, target year, and – for
classified sources – the prior-year read scope and the new WEG prepare scope
separately. The non-writing preview uses current confirmed
gross costs by service period; items spanning several years are rounded to the cent per item
by inclusive days, credits are netted. Superseded/unconfirmed
costs do not count; negative net categories, inactive or ambiguous
categories require review instead of silent omission. Reserves are separate.

Explicitly edit/confirm plan amounts and the reserve suggestion. Only
an uncalculated draft is created, with amounts and category IDs retained after reload;
source changes require a new preview (409). No automatic
data-basis attestation or finalization. Existing costs and old plans
remain unchanged. If the creation response is unclear, check the plan list first, do not
automatically create again. The [UI-only acceptance](../../DEPLOY.md#previous-year-plan-proposals-t54-no-new-migration)
verifies plan 2027 from actuals 2026,
7,000 EUR costs + 6,000 EUR separate reserve as well as edited 7,100.25 + 6,500 EUR
and desktop/smartphone reload.


## Persons key and household history

On each unit page, open “Haushalt bearbeiten”. Add dated “Belegung” counts and,
where needed, “Leerstand” counts. A vacancy row suggests one person; edit it if
necessary and save the history. Dates are inclusive. Each count continues until
the next saved date in the same occupied/vacancy stream. Removing all rows and
saving clears the history. Counts contain no household names.

Persons-key tenant statements read this shared history, rather than per-statement
head counts. The statement's structured-input panel links to each unit editor.
The position note shows person-days; a household change or tenant change is
weighted using the counts valid on those actual days. A saved zero is allowed.
Missing occupied input blocks from the first uncovered day, even if a vacancy
count exists, and missing vacancy input likewise needs an explicit saved value.
The vacancy share remains with the owner.

For 2026, Anna's two persons through May and three from June give 944 person-days.
Bernd's one person from March gives 306, plus 59 vacant days at one person. A
1,250-euro persons-key cost splits into 901.45 / 292.21 / 56.34 euros for
Anna / Bernd / owner. Constant counts keep their previous relative shares.
Existing finalized statements retain their frozen values and rendering after
household edits. Upgrading to migration 0164 does not infer a history from older
per-statement values; enter the history before making new persons-key calculations.


The saved statement view includes “Leerstand – Eigentümeranteile” when its
snapshot contains vacancy person-days. It directly lists each permitted unit's
saved person-days and owner amount, including unit 2's 59 person-days and
56.34 euros in the example above. These are stored results, rather than a
subtraction from tenant amounts. Unit numbers also come from the snapshot;
later household edits do not change them. A partial accounting scope discloses
only its units. Existing PDFs remain unchanged.

Migration 0165 retains larger raw person-day numerators and denominators. For
two constant 1,370-person households in 2026, both preview and saved/finalized
statements show 625.00 euros with bases 500,050 / 1,000,100. No input cap or quota
normalization is required.
