# Core journeys

Written from the point of view of a private landlady, not derived from the code. This file is the
truth a blind acceptance run checks against. Legal expectations follow the BGB; where an
interpretation can be disputed, the journey says so. Format and rules: [README.md](README.md).

The journeys build on each other: journey 0 puts Verwalino into operation, journey 1 creates the
data that journeys 2 to 5 work with. Journey 6 stands alone.

The [money-input twin](../../features/journeys/money_inputs.feature) covers the tenancy amounts
of journey 1 and manual 60 EUR cost entry of journey 2 at 1280 and 360 px. It also checks German
field feedback for invalid money. Other steps remain outside this focused twin; the remaining
twins come with #163–#176 and the twin of journey 6 with #160.

The [Heute overview twin](../../features/journeys/dashboard_greeting.feature) checks the
“Arbeitsübersicht” heading and separate organization context on desktop and phone. The
[responsive dashboard scenario](../../features/responsive_property_dashboard.feature) covers finding
a due task, opening its file, returning to the filtered list on a phone and completing the task.

**Reference date:** The statement runs to October 2026 and the figures are those as of 31.10.2026.
Rents for November and later that are already due on the day of the run (November: third working
day = 04.11.2026) rightly show as open.

**Notation:** Amounts are written here as 14,660.00 €; the software shows them in German notation
(14.660,00 €). German terms in quotes are quoted verbatim from the law or the software.

## Sample data „Musterhaus“

| | |
| --- | --- |
| User | Sabine Muster, a private landlady, owner of the property |
| Property | Musterstraße 1, 12345 Musterstadt; account DE75512108001245126199 |
| Statement | [sparkasse-2026-01-10.csv](data/sparkasse-2026-01-10.csv): January to October 2026, Sparkasse format CSV-CAMT, example IBANs, fictional data |

| | Unit 1 (ground floor) | Unit 2 (upper floor) |
| --- | --- | --- |
| Tenant | Anna Beispiel | Bernd Test |
| Start of tenancy | 01.01.2026 | 01.03.2026 |
| „Nettokaltmiete“ (net rent excluding service charges) | 750.00 € | 600.00 € |
| Advance payment for operating costs | 150.00 € | 120.00 € |
| Monthly amount due (total rent) | 900.00 € | 720.00 € |
| Deposit | 2,250.00 € (= 3 times the net rent, the maximum under § 551 BGB), paid in one sum | none |

The statement contains: all rents on time and in full, except Anna's April payment (800.00 € on
07.04.); the deposit; ten advance payments for general electricity; the building insurance; and one
private Amazon booking.

## Journey 0: Putting Verwalino into operation with the setup token

**Goal:** Sabine has self-hosted Verwalino and sets it up.
**She does:** opens the setup page with the one-time token that the portable install printed,
creates her property-management organization and her account, and signs in.
**Expected:**
- With the token the setup works without outside help; afterwards Sabine is signed in.
- The token is spent: a second attempt with it is refused.

**Checked by:** agent
**Also at 360 px:** no
**Automated:** not yet

## Journey 1: Creating the property

**Goal:** Sabine maps her house.
**She does:** creates the Musterhaus with both units, both tenancies and Anna's deposit.
She enters Anna's amounts as “750,00”, “150,00” and “2.250,00”; invalid “abc”
shows a German field problem and keeps her input. A separate heating advance may be zero.
**Expected:**
- The overview shows one property, two units and two running tenancies with the amounts of the
  table.
- The new MIET property's details and new-unit form ask for no MEA setup while no unit has
  a recorded MEA. A new WEG property's details offer “MEA-Skala bestätigen” with
  “Skala noch nicht bestätigt” and its new-unit form offers “MEA (Miteigentumsanteil)”.
- If she adds “Wohnung 1” a second time, saving is refused with “Eine Einheit mit dieser Nummer
  gibt es in diesem Objekt schon.” The form keeps the entered number so she can correct it.
- **Additional check, deposit:** if Sabine mistakenly enters 2,400.00 € for Anna (more than three
  net rents), saving is refused with „Die Kaution darf höchstens drei Nettokaltmieten betragen
  (2.250,00 €).“ and her input is kept. She then enters the correct 2,250.00 € and saves.
- Sabine finds every step without having to guess. Where she hesitates, that is a finding.
- With Anna and Bernd both unmarked, the empty new-tenancy selection explains the
  route through “Personen” and “Rollen / Profile”. Sabine follows it, marks only
  Anna as a tenant and returns through “Bestand” to the unit: Anna is selectable,
  Bernd is absent and the hint is gone. The empty ownership form gives the
  analogous route for the owner profile.

**Checked by:** agent
**Also at 360 px:** no
**Automated:** tenancy money entry and deposit refusal/correction at 1280 and 360 px, in [money_inputs.feature](../../features/journeys/money_inputs.feature); new MIET/WEG MEA guidance at both widths in [property_mea.feature](../../features/journeys/property_mea.feature); duplicate unit number refusal and unit area entry/correction at both widths in [unit_numbers.feature](../../features/journeys/unit_numbers.feature); empty tenant/owner selection, profile designation and return navigation at both widths in [profile_hints.feature](../../features/journeys/profile_hints.feature)

## Journey 2: Importing the bank statement and assigning the payments

**Goal:** Sabine wants to know who has paid.
**She does:** uploads the original Sparkasse CSV-CAMT without rewriting dates and assigns
what Verwalino does not assign by itself.
**Expected:**
- The first import holds 31 transactions with counterparty names and IBANs.
  Anna Beispiel's 800.00 € receipt on 07.04.2026 suggests her lease.
  Select this receipt and review its „Umsatzakte“ with the account, counterparty,
  dates and amount. With the long dwelling label „Wohnung 1 mit Wintergarten am
  langen Sonnenhof“, open „Aufteilen“, enter a note, cancel and confirm the
  receipt stays „Neu“. An over-allocation of 650.01 + 150.00 EUR shows
  −0.01 EUR remaining and keeps both amounts and the note on rejection.
  Correct the rent to 650.00 EUR and book once. Confirm the result names the
  receipt and both booked amounts, then return to the same account and „Neu“
  filter. Reload and find Anna's receipt under „Zugeordnet“, with exactly two
  linked booked payments for 650.00 and 150.00 EUR. At 360 px, verify the
  complete tenancy label, keyboard focus and the return to the selected row;
  at 1024 px the list and the file share the workspace.
- Anna: January to October all paid, only in April 800.00 € instead of 900.00 € →
  **100.00 € open**. The payment on 07.04. was **on time** (see journey 3), only too low.
  In “Mietkonto”, keep 01.01.–31.12.2026 and set “Fällig am” to 01.11.2026:
  “Saldo” is 1,900.00 €, “davon fällig” is 100.00 € (“Rückstand”), and
  “noch nicht fällig” is 1,800.00 € (November/December). Change only “Fällig am”
  to 04.11.2026: the due part becomes 1,000.00 €, the future part 900.00 €,
  and “Saldo” stays 1,900.00 €. This compares due dates against currently booked
  allocations; it does not reconstruct past booking history.
- Bernd: March to October paid in full, nothing open.
- Anna's 2,250.00 € of 02.01. are the **deposit**, not rent. Split the receipt as “Kaution”,
  select Anna's tenancy and enter `2.250,00`. Invalid text keeps the split open with
  guidance for the amount and leaves the receipt unassigned.
- General electricity (10 × 60.00 € = 600.00 €) and the building insurance (312.00 €) are expenses
  of the property.
  Enter and confirm the January electricity cost for 60.00 €, then assign its
  −60.00 € bank debit to that existing cost. The debit becomes “Zugeordnet”, the
  cost has 0.00 € remaining bank coverage, and the year still counts 60.00 € once.
- The private Amazon booking (34.99 €) belongs to nothing and is counted nowhere.
- If Sabine uploads the same file a second time, no booking is created twice.
- **The building-insurance invoice.** Sabine uploads the insurer's scanned invoice of 312,00 €, dated
  15.01.2026, vendor „Musterversicherung AG“ (the IBAN it prints is the one of the statement's debit line), under
  „Belege“ and opens it. Nothing is posted by the upload, and „Dokument ansehen“ always shows the original.
  - Where the invoice worker runs and an administrator has switched on „Teilungserklärungen importieren und
    Rechnungen auswerten“ (provider key and confirmation, a model under „Dokumente einlesen“ and one under
    „Informationen extrahieren“), the scan is read by the reading model and the fields are filled by the extraction
    model. The page reads „Felder vorbereitet · bitte prüfen“ and proposes **312,00 €**, **15.01.2026**,
    „Musterversicherung AG“, the number RE-2026-0042 and, in the row „IBAN des Rechnungsstellers“, the insurer's IBAN of
    the statement's debit line in groups of four; the card „Verbrauch der KI-Verarbeitung“ lists the
    reading and the extraction model with their usage. Sabine reviews the proposal, the IBAN included, and creates the
    cost herself; an IBAN the model misread is not proposed and the row reads „nicht erkannt“.
  - Without that configuration, with a failing provider or an exhausted monthly budget, the page says in German
    what happened, that the original is kept and that nothing was applied, and what was already used stays
    visible; Sabine enters the 312.00 € by hand („Kostenposition erstellen“). An organization that confirmed the
    provider before invoices were covered is asked once more, and until then nothing is sent.
  - An equivalent XRechnung or ZUGFeRD is read directly: „Als E-Rechnung erkannt“ with the same values, no usage and no
    provider call, with or without any AI configuration.
  - Where the operator switched invoice processing off (`HV_INVOICE_EXTRACTION_ENABLED=false`), the page says „Die automatische
    Verarbeitung ist auf diesem Server abgeschaltet.“, keeps the original and Sabine enters the cost by hand.
- **The same kind of document through „Posteingang“.** Sabine puts a scan with two documents into the inbox: a four-page
  original with the building-insurance invoice on pages 1 and 2 (312,00 €, number RE-2026-0042, „Mustermann Versicherungen AG“)
  and a water bill on pages 3 and 4 (99,00 €, „Stadtwerke Test GmbH“, the two pages scanned). Unstructured originals are no
  longer read locally: they go to the organization's models, never to a text-recognition program on the server, and an upload
  of more than one page is **not sent as a whole**.
  - A multipage upload waits. The batch page counts it under „Zur Sichtung“, names the stage „Aufteilung ausstehend“ and says in
    German what Sabine has to do (confirm how the original divides under „Seiten zu Belegen zusammenstellen“, either the
    documents it falls into or the whole original as one document) and that nothing was sent to a provider; the source page
    says „Wartet auf die Aufteilung“ with the same sentence and offers nothing to retry. A single-page upload is processed at once.
  - From „Posteingang“ choose „Stapel öffnen“ and „Belege und Vorschläge ansehen“. Match the batch and file to the scan.
    On a phone, „Zum Dokumentenstapel“ returns focus to the same file's link. Open it again. Create pages 1–2 and 3–4
    with „Weiteren Seitenbereich anlegen“. Select only 1–2 and check that pages 3 and 4 are named as missing. Also select
    1–4 and check that pages 1 and 2 are marked „mehrfach enthalten“. Neither selection can be saved even with a reason and acknowledgement.
  - Select only 1–2 and 3–4. Inspect both with „Beleg auswählen“ and „Originalseiten ansehen“. Compare the pages with
    „Original zur Prüfung öffnen“. At 360 px, „Zurück zur Aufteilung“ restores focus and keeps the choices. Reload
    and check both ranges and the reason. The acknowledgement must be unchecked and saving disabled. At 1024 px the
    original and the choices sit side by side. Before acknowledging, check that the draft lists pages 1–2 for Beleg 2
    and pages 3–4 for Beleg 3 for extraction. It says „Beleg 1 (Seiten 1–4) wird nicht ausgewertet.“ Acknowledge and choose „Aufteilung speichern“. Deselect 3–4, choose „Aufteilung abbrechen“
    and reload. Version 1 still includes both documents. Reopen each and check the page numbers against its evidence below.
  - Check the proposed destination under „Vorgeschlagener Abrechnungskreis“. On an existing adopted allocation,
    check the entries under „Bestätigte Kosten“. Under „Übernommene Zuordnung“ follow „Freigegebenes Original zu allen Teilkosten öffnen“ into the retained document.
    Confirm that „Dokument ansehen“ is available. A proposed destination alone does not establish an adoption or a posted cost.
  - Where an administrator has switched on the AI import (key, a model under „Dokumente einlesen“ and one under „Informationen
    extrahieren“) and confirmed the text that names the inbox, each document is, once the division is saved, read **from its own
    pages only**, each page once: pages 1–2
    propose 312,00 € and „Mustermann Versicherungen AG“, pages 3–4 propose 99,00 € and „Stadtwerke Test GmbH“, and neither
    proposal mentions the other document. Every value shows its page and its passage („Fundstelle auf Seite 4 · vom
    Lesemodell gelesen“ with „Gesamtbetrag 99,00 EUR“ for a scanned page, „… · PDF-Text“ for a page with text); a value the
    document does not support says „Keine Fundstelle bestätigt“. The card „Verbrauch der KI-Verarbeitung“ lists the reading
    and the extraction model with their usage. The whole original (pages 1–4), which is no part of the saved division, is never
    sent and shows „Nicht Teil der Aufteilung“ above „Dieser Beleg gehört nicht zur bestätigten Aufteilung des Originals und wird nicht ausgewertet.“ Had Sabine confirmed the whole original as one document
    instead, it would be read once with its four pages. Nothing is posted; the original can be downloaded.
  - A structured e-invoice in the inbox (XRechnung or ZUGFeRD) shows „Fundstelle im XML“ with its values, no usage card, and
    nothing is sent to a provider, with or without any AI configuration.
  - Without the AI import, with a failing provider or an exhausted monthly budget, the batch page and the source page say in German
    what happened, that the original is kept and that nothing was applied; what was already used stays visible, and „Auswertung
    erneut anfordern“ stays available once the cause is removed.
  - An organization that confirmed the provider before the inbox was covered keeps its declaration import (and its invoices where
    its text named them). Its inbox documents wait with the sentence that the organization has to confirm again, until an
    administrator ticks the confirmation once more under „KI für Ihre Organisation“ without entering the key; the card names the
    inbox and, where the operator switched invoice processing off, no invoices. Then „Auswertung erneut anfordern“ reads the document.
  - In every stack the declaration worker, which has the session secret and the route to the provider, reads the documents; the
    inbox worker has neither and never reads one. While no declaration worker runs, a document stays queued and Sabine
    enters the values by hand.

**Checked by:** agent
**Also at 360 px:** no
**Automated through the browser:** original Sparkasse preview/import, Anna's partial-rent
suggestion, duplicate detection and refusal of a statement for another account in
[sparkasse_statement.feature](../../features/journeys/sparkasse_statement.feature);
the January electricity assignment and unchanged yearly expense run at 1280 and 360 px there;
manual “60,00” cost entry in [money_inputs.feature](../../features/journeys/money_inputs.feature).
The Sparkasse twin also selects Anna's April receipt and opens its split with a
long dwelling label at 1440, 1280, 1024, 800 and 360 px: the explanation remains complete, labels sit above fields,
target and note span the row, and both bottom actions remain reachable. It corrects
an over-allocation without losing inputs and books 650.00 EUR base rent plus
150.00 EUR operating advance against her 800.00 EUR receipt. It checks cancel,
mobile return and focus, the identified booking receipt, the unchanged filter
and exactly two linked booked payments after reload. The same twin checks a
separate synthetic 2,250.00 EUR deposit receipt at 1280 and 360 px: it rejects an
invalid amount, then books the exact grouped amount to the selected tenancy.
The full-year account cutoff is automated at 1280 and 360 px in
[rent_account_due.feature](../../features/journeys/rent_account_due.feature).
The building-insurance invoice is automated in
[invoice_model_processing.feature](../../features/journeys/invoice_model_processing.feature) with the real worker and
fake providers: the scan read by both models (proposal 312,00 € / 15.01.2026 / „Musterversicherung AG“ and the IBAN of the
statement's debit line in „IBAN des Rechnungsstellers“ at 1280 and 360 px, the usage of both models, the IBAN that the
invoice prints reaching the extraction model and the stored source text), XRechnung and ZUGFeRD read with no provider built
and the same IBAN read from their payment data, a provider failure and the
unconfigured organization explained in German with the original kept. The API-level
[invoice_model_processing.feature](../../features/invoice_model_processing.feature) adds the confirmation that predates
invoices, a misread IBAN that is not proposed, the exhausted monthly budget and organization isolation. A real provider belongs to no automated run.
The inbox is automated in [inbox_model_processing.feature](../../features/journeys/inbox_model_processing.feature) with the real
workers and fake providers in a real browser at 1280 and 360 px: the four-page scan that waits (batch page and source page say in
German what to do and that nothing was sent), is divided and confirmed on the source page, and then has each of its two documents
proposed from its own pages while the whole is never sent (amounts, number and vendor from the sample, page and passage of every value, the scanned
pages read by the reading model, the usage of both models), a structured e-invoice with no model call and no usage, the
organization that confirmed the first text asked once for the inbox without its key and then read, the AI import off and a
provider failure explained in German with the original kept and the usage visible. The API-level
[inbox_model_processing.feature](../../features/inbox_model_processing.feature) adds the upload confirmed as one document and read whole,
the single page processed at once, the monthly limit and organization isolation.
The stack of the twin runs with the operator's switch for invoice processing off, so its card names the inbox and no invoices. A real provider belongs to no automated run.
The remaining assignment checks still require blind acceptance.

## Journey 3: Dunning letter to Anna

**Goal:** Sabine asks Anna in writing for the missing 100.00 € of April.
**She does:** enables automatic interest in **Mahneinstellungen** as an administrator.
In **Offene Posten**, select the Musterhaus rental scope and 01.04.–30.04.2026.
Anna Beispiel paid 800.00 € of 900.00 € on 07.04.2026. Check the „Zeitraumsaldo“ of 100.00 €.
Use „Mahnentwurf vorbereiten“ and check Anna, the unit, tenancy, scope and both dates.
Set „Stichtag“ to 01.11.2026 and choose „Abbrechen“. Check that the same filtered item
has keyboard focus, including on the phone. Reopen it, set the same cutoff and choose
„Entwurf anlegen“. Reload the saved draft, check principal and interest separately and
return via „Zurück zu den offenen Posten“. Reopen the saved draft under **Mahnungen**,
choose „Mahnung ausgeben“ and open the issued PDF. Issuing alone proves no delivery.
**Expected:**
- **Due date:** third working day of the month (§ 556b BGB). In April 2026 the 03.04. (Good
  Friday) and the 06.04. (Easter Monday) are public holidays, and Saturday does not count.
  Working days: 01.04., 02.04., 07.04. → due on **07.04.2026**, in default from **08.04.2026**
  without a reminder (§ 286 Abs. 2 Nr. 1 BGB).
- Principal 100.00 €, correct tenant, unit, month April 2026.
- Creating a notice opens its saved draft immediately, without a not-found page,
  manual reload or second creation.
- **Default interest** (Anna is a consumer: base rate plus 5 percentage points, § 288 Abs. 1 BGB)
  on 100.00 € from 08.04.2026:
  - 08.04. to 30.06.2026: 84 days at 6.27 % (base rate 1.27 %) = 1.44 €
  - from 01.07.2026 at 6.52 % (base rate 1.52 %): 0.0179 € per day, to 31.10.2026 (123 days)
    = 2.20 €
  - **to 31.10.2026 together 3.64 €**, afterwards just under 2 cents per day up to the date of the
    dunning letter. Deviations up to 5 cents (how the first and last day are counted) are not a
    finding.
- The document can be downloaded or printed and is readable on a phone (360 px).

Run the separate owner-draft check with automatic interest off, before enabling it for Anna.
Use unpaid 2026 Hausgeld of 400.00 € per month, with Karl Weiß owning January–June and
Lena Roth owning July–December. On **Mahnungen** → „+ Neue Mahnung“ choose „Empfängertyp *“ „Eigentümer“, then the
„WEG-Objekt *“ and „Einheit *“ 2 (a unit, not an owner: the form offers no single owner). Create one notice for unit 2
from 01.01.2026 to 30.06.2026, then one from 01.07.2026 to 31.12.2026, for the 2026 plan as of 15.01.2027. Each draft opens
immediately with 2400.00 € principal and exactly its six months, addressed to the owners of its months („Karl Weiß“,
then „Lena Roth“). A period across the change, 01.01.2026 to 31.12.2026, is refused with „Im gewählten Zeitraum wechselten
die Eigentümer der Einheit 2 am 01.07.2026. Bitte wählen Sie einen Zeitraum davor oder danach.“ and no draft. With interest off
the **Beträge** card shows „Verzugszinsen“ as „nicht berechnet“ with the sentence why, not „0,00 €“; enabling the
setting afterwards changes neither draft.

Separately, create a manual plan for one owner with all shares, 7,200.00 € in annual costs
and zero reserve. Calculate the 600.00 € monthly advance, cancel finalization, return to
the list and reopen the draft. The annual cost is still editable and the monthly advance
still shows 600.00 €. Confirm the data basis and finalize; the saved annual and monthly
advances remain 7,200.00 € and 600.00 € at desktop and 360 px.

**Checked by:** agent
**Also at 360 px:** the dunning letter
**Automated:** [readable issued notice](../../features/journeys/dunning_notice.feature)
checks the April handoff at 1440, 1024 and 360 px, including browser Back, cancel, keyboard focus,
the saved principal and interest after reload and the return to the same filtered item.
It checks the first detail response for both drafts of unit 2 (January to June, July to December, addressed to Karl Weiß and
Lena Roth) and an ordinary tenant draft, with no reload and no duplicate. The tenant and owner fee checks set the
standard first fee to 2.50 EUR and enter `0,00` in each form at 1280 and 360 px. The
saved fee is zero; principal and total match with interest off. Unit drafts show their six months at
1280 and 360 px. It also checks four-digit principal, interest and open amounts without horizontal
scrolling at 1280 and 360 px, plus the German issue-time display. Its scope scenario
explains the missing Abrechnungskreis in German at both widths; with the first scope selected,
June rent of 850 EUR paid 100 EUR and 900 EUR into the accounts of two scopes yields no notice, and
a July notice opens with 850 EUR principal. Its April
scenario checks the explicit `Zinsbeginn: 08.04.2026` in the issued detail at
both widths and in the downloaded PDF. The separate
[interest/PDF scenario](../../features/dunning_interest.feature) checks frozen
amounts, both published rates, the issued PDF, and the ledger's separate notice information. For a
residential and a commercial unit it also checks that the issued detail (at 1280 and 360 px) and the
PDF name the applied premium (5 or 9 points) and that it follows from the unit's usage.
The [unit notice scenarios](../../features/dunning_owner_unit.feature) also make the notice of unit 2 of Bernd Brandt and
Carla Brandt in the form at 1280 and 360 px („Einheit *“ lists the units of the chosen property, no „Eigentümer *“), read
its draft (January and February, 80,00 €, „Bernd Brandt und Carla Brandt“), the list and the issued PDF, and read a notice
made per owner before the unit decision under its one owner. With Carla Brandt at „Seeweg 2, 20095 Hamburg“ and Bernd Brandt
at „Dachweg 1, 10115 Berlin“ (#1134) the same notice is made and issued, and its PDF holds two letters of level 1 and 80,00 €,
one to each address, each naming both owners.
The [organization settings scenarios](../../features/dunning_settings.feature) also verify
the second-level fee and the residential and commercial premiums, and that the PDF and the notice
data state the unit's usage as the rule. The
[manual plan journey](../../features/journeys/economic_plan_reserve.feature)
checks cancellation, reopening and finalization at both widths.

## Journey 4: Rent change for Anna

**Goal:** Anna and Sabine agree on a new net rent of 780.00 € from 01.01.2027 (an agreement under
§ 557 Abs. 1 BGB is possible at any time, both consent).
**She does:** enters the change.
**Expected:**
- From January 2027 Anna's monthly amount due is 930.00 €; until December 2026 it stays 900.00 €.
- Payments so far and the open April amount stay unchanged.
- **Additional check, only if Verwalino offers a rent increase request under § 558 BGB,** made
  after the change above is entered: such a request to Anna taking effect before 01.04.2028 is
  rejected by Verwalino or comes with a warning. The rent must have been unchanged for 15 months
  when the increase takes effect, and the agreed increase of 01.01.2027 starts that period again
  (only increases under §§ 559 to 560 BGB do not count).

**Checked by:** agent
**Also at 360 px:** no
**Automated:** [rent_change.feature](../../features/rent_change.feature) checks the dated
history and rent account, including a combined advance of 240.00 EUR and a total of
990.00 EUR with 750.00 EUR net rent. [advance_split.feature](../../features/advance_split.feature)
checks the separate and combined annual statement values, the July transition, and April's
shared due date. The [annual settlement journey](../../features/journeys/rent_change_settlement.feature)
derives a year-only €2,340 advance after an initial calculation, reopens the draft without the old
balance, and checks the €560 payable result after recalculation and finalization.

## Journey 5: Annual overview and Anlage V

**Goal:** Sabine wants to see, for her tax return, what came in and went out so far in 2026.
**She does:** opens the annual overview 2026 and the Anlage V assignment, downloads the CSV, and
also looks at it on the phone.
**Expected (as of 31.10.2026):**
- Received in total: **14,660.00 €** (Anna 9 × 900 + 800, Bernd 8 × 720).
- Of that **rental income 12,200.00 €** and **service-charge payments 2,460.00 €**, if Anna's
  partial payment first settles the advance payment (see note): Anna 7,400 + 1,500, Bernd
  4,800 + 960.
- The deposit (2,250.00 €) is **not** counted as income.
- Expenses of the property: **912.00 €** (600.00 € electricity + 312.00 € insurance); the 34.99 €
  are missing from it.
- The figures in the view and in the downloaded CSV agree.

**Note, partial payment:** In April Anna transfers 800.00 € against an amount due of 900.00 € (750
net rent + 150 advance payment) and does not say what for. Under § 366 Abs. 2 BGB the claim that
gives the landlord less security is settled first. By the widespread view that is the advance
payment, because after the settlement period has expired it can no longer be sued for. Then
100.00 € of **net rent** are missing. If Verwalino does it the other way round, the total is the
same and only the split differs: a question left open for the owner to decide.

**Checked by:** agent
**Also at 360 px:** the annual overview
**Automated:** [annual income twin](../../features/journeys/annual_income.feature) covers
receipts, the separate deposit, Anlage V income and both CSV totals at desktop and
360 px. Expense coverage remains outside this twin.

## Journey 6: Creating an owners' association from the declaration of division

**Goal:** Sabine takes over the management of a condominium association (WEG) and does not want to
type the property in by hand.
**She does:** looks in Verwalino for the way to upload a declaration of division and uploads
the [fictional scanned declaration](data/teilungserklaerung-lindenallee-12.pdf). It describes WEG Lindenallee 12, 01234 Musterstadt: apartments 1 and 2 each own 450/1,000; garage G1 owns 100/1,000. The independent expected sum is 450 + 450 + 100 = 1,000, equal to the printed denominator. An administrator first stores the organization's provider key in Einstellungen, loads the provider's models and chooses two **different** ones: one under „Dokumente einlesen“ (reads the pages, must take images) and one under „Informationen extrahieren“. They save, reload the page and see both choices unchanged, and enable the import. The same model may be chosen for both roles; this journey uses two.
**Expected:**
- Either Verwalino creates a property from it with all units, per unit the number, the kind
  (apartment, garage, …) and the co-ownership share, and the shares add up to the denominator of
  the declaration of division; for that Sabine checks some units against the document. The scan
  has no text layer: the page is read by the reading model, not by a local text-recognition
  program, and the review shows apartments 1 and 2 at 450/1,000 each and garage G1 at 100/1,000,
  each with page 1 of the scan as its source.
- The screen shows „Verbrauch je Importlauf“ with „Dokumente einlesen“ (the reading model) and
  „Informationen extrahieren“ (the extraction model) apart, each with its tokens and cost or
  „kein Preis bekannt“, and the run total below. The provider's records show that the reading
  model was asked only for the page and the extraction model only for the extraction passes.
- When the cited passage for apartment 2 is absent, „Übernahme“ names „Einheit 2 · Obergeschoss“.
  Its heading takes Sabine to that card by mouse or keyboard. She compares the value with page 1
  and accepts it. After all decisions the approval is available, and the property has all three units.
- For an existing WEG Lindenallee 12 with the same address and an unconfirmed scale, the review
  asks for „MEA-Nenner“. Sabine accepts 1,000 and the other proposals. Approval confirms the
  scale and adds units 1, 2 and G1 with 450, 450 and 100 shares respectively.
- Or Verwalino tells Sabine clearly that this is not possible here and what she can do instead:
  without a model under „Dokumente einlesen“ the import does not start, and a model that cannot
  read images or a reached limit is explained in German on the import screen, with the uploaded
  original kept and nothing applied. A way that is offered and then fails or loads forever is a defect.
- In any case: where it ends and what Sabine sees there. For this journey that is the most
  important result.

**Checked by:** agent
**Also at 360 px:** result page, AI settings and the review with a missing passage

If apartment 2 is missing, Sabine sees „Es fehlen Einheiten: Erfasst sind 2 Einheiten mit 550 von 1.000 Miteigentumsanteilen, 450 fehlen.“ above the budget. With no units she sees „Es wurden keine Einheiten erkannt. Von 1.000 Miteigentumsanteilen ist keiner zugeordnet.“ Both notices fit at 360 px. Two spellings of Obergeschoss give one location with both passages and allow creation.

**Automated:** [real-browser twin](../../features/journeys/declaration_import.feature): the administrator chooses the two models in Einstellungen, the worker takes both from the saved settings and runs with offline deterministic reading and extraction providers (`backend/tests/offline_declaration_import.py`, which the user check of a PR can also run by hand, see [README.md](README.md#where-a-run-happens)). The twin also checks keyboard navigation to a missing passage using `--core-answer passage-not-on-page` and the import into an existing property with an unconfirmed MEA scale. Live model discovery and import require the separate authorized user check.

## Operating cost draft acceptance check

In „Abrechnungen“, select the outgoing tenant „Periodentest“ for unit 1 of a
property with a long name. The lease runs from 1 January 2020 through 30 September
2025. „Nachmieter B“ moves in on 1 October. Check that the offered 2025 billing
period ends on 30 September. Enter both advances as zero and choose „Anlegen“.
The saved draft opens immediately for the outgoing tenant.

Confirm the data basis and choose „Berechnen“. For „Grundsteuer“ of 3.650,00 €
for all of 2025, the only unit bears the full area share and the outgoing tenant
pays 2.730,00 € for 273 of 365 days. Open „Kostenposition und Beleg ansehen“
with Enter. Verify the full service period and use „Zurück zur Kostenaufstellung“
to return focus to the same charge. Cancel „Finalisieren“ and reload. The same
calculation must remain a draft. Confirm finalization and reload again to verify
the immutable result. Separately, with the [unassigned bank account](../../features/settlement_finalize_blocked.feature),
check that the refusal identifies the account and links to „Bankkonten“.

The [browser twin](../../features/journeys/operating_cost_draft.feature) checks
the picker and calculated draft at 1440, 1024 and 360 px, the first detail response,
keyboard return on mobile and both reloads. The separate user check in issue #373 repeats creation ten times across
synthetic leases and periods.

## WEG annual statement acceptance check

In „WEG-Abrechnungen“, open the 2026 statement of WEG Gartenstraße 5 made from the
[Anna Berg fixture](../../features/weg_settlement.feature). Choose „Einheit 1 · Anna Berg“.
Compare the stored plan of 7.200,00 €, costs of 6.400,00 €, paid Hausgeld of
6.600,00 €, the provisional assessment credit of 800,00 €, arrears of 600,00 €
and the resulting credit of 200,00 €. The association, unit, period, owner and
status identify the selected statement at 1440, 1024 and 360 px. Use
„Kostenaufstellung ansehen“, then „Zurück zur Einzelabrechnung“ and verify focus.
Return to the list of units, open unit 2 and return to unit 1. Reload and verify
that Anna's review remains selected. Verify that the annual-statement list
shows the association total without Anna's name or unit. Reopen the statement
and check that Anna's selection returns. A finalized but unresolved assessment remains provisional. Linking the
accepted resolution on 20.04.2027 marks it as resolved and leaves unit amounts
and posted payments unchanged. Cancel a draft finalization and confirm that the
draft and the selection remain. Check the absent-plan and missing-resolution
steps with the appropriate role. A long owner name and receipt filename remain
readable at 360 px.

**Automated:** [selected unit browser twin](../../features/journeys/weg_unit_statement.feature)
checks the draft and final review, long values, focus, selection, amounts, reload,
list return, responsive layout and unchanged payments. Other resolution and
prerequisite scenarios live in [the WEG feature](../../features/weg_settlement.feature).

## Not covered

- **Registration** (hosted operation): the confirmation links point to the public host. It could
  only be checked on a hosted test instance.
