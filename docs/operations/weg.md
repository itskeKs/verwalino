# Homeowners' associations (WEG)

Special levies and PDF invitations to owners' meetings.

## Changing a Wirtschaftsplan

Under „Wirtschaftspläne“, choose the property and both dates. The form links existing plans
for that period across all loaded scopes until you select an „Abrechnungskreis“, then only
for that scope. Open an existing „Entwurf“ to continue it. For a „Finalisiert“ plan, follow
its link and choose „Korrektur erstellen“. „Anlegen“ can create another draft, but you
cannot finalize a second plan for that period in the same scope.

## Assigning a unit to its owner

The Wirtschaftsplan and the annual settlement need an owner of every unit with a MEA on the first day of
the plan; without one „Berechnen“ stops. The assignment is a row of the unit's ownership history
(„Eigentümer-Historie“, „+ Eigentum“ on the unit page, with „Gültig ab“ and „MEA-Anteil“). Three entries
lead to that one form; none of them writes anything itself:

- **Person page.** A person marked with „Als Eigentümer kennzeichnen“ gets the card „Eigentümer von
  Einheiten“. It lists the units the person owns (ownership rows of the person's owner profiles, corrected
  ones left out) with „Von“, „Bis“ and „MEA-Anteil“, or says „Für Sie ist keine Einheit sichtbar, die dieser
  Person als Eigentümer zugeordnet ist.“ (only rows the viewer may read are listed, so this is not a statement
  that the person owns no unit). Whoever may write the person's history (administrator or clerk, with preparation
  rights for the person) chooses a unit under „Einheit“ (units of WEG, MISCH and SEV objects, grouped by
  object) and „Eigentum zuordnen“; the unit page opens with the form „Neues Eigentum anlegen“, the person
  already selected and the cursor in „Gültig ab“.
- **Unit list.** Every row of a WEG, MISCH or SEV object offers „Eigentümer zuweisen“ beside „Bearbeiten“ (its accessible name
  names the unit, „Eigentümer zuweisen, Einheit 1“); the unit page opens with the same form, the owner still to be chosen.
- **Address.** `/objekte/<object id>/einheiten/<unit id>?eigentum=neu` opens the form on a unit page that the
  user may write, `&eigentuemer=<owner profile id>` selects the owner (`ownershipEntryPath` in
  `frontend/src/lib/ownershipEntry.ts`). The address is
  consumed on opening, so a reload or „Abbrechen“ does not bring the form back; an unknown owner leaves the
  selection empty, and a reader sees the page without the form.

The [browser scenario](../../features/unit_ownership_entry.feature) walks both entries at 1280 px and
360 px, saves the assignment from 01.01.2020 and calculates the Wirtschaftsplan of 2026.

## Missing economic plans and annual settlements

A missing economic-plan detail shows “Wirtschaftsplan nicht gefunden.”; a missing
WEG settlement detail shows “WEG-Abrechnung nicht gefunden.”. The settlement's
input-owner read uses the same explanation when its run is missing. These reads
retain HTTP 404 and the existing `detail` string, including for foreign organizations.
The pages show German domain messages without the technical “ApiError:” prefix.
The WEG review translates legacy English access and missing-record details,
prompts for sign-in on 401 and offers „Erneut laden“ for failed loads.
The [missing-record journey twin](../../features/journeys/missing_weg_objects.feature)
checks the visible detail explanations at 1280 px and 360 px; the
[organization-isolation feature](../../features/organization_isolation.feature)
checks that foreign financial records remain indistinguishable from missing ones.

## Review a selected unit's annual statement (#1406)

Open „WEG-Abrechnungen“, select the year's „Details“ and choose „Einheit 1 · Anna Berg“
under „Einzelabrechnungen“. The „Abrechnungskontext“ identifies association, period,
unit, owner and actual status. The selected unit's costs, plan and provisional
Abrechnungsspitze are distinct from the owner's Hausgeld and resulting payment.
The owner-wide amounts remain owner-wide even when the owner has several units.
For the example in [the WEG feature](../../features/weg_settlement.feature), compare
7.200,00 € annual plan, 6.400,00 € costs, 6.600,00 € booked payments, 800,00 €
assessment credit, 600,00 € Hausgeld arrears and a 200,00 € resulting credit.
Choose „Kostenaufstellung ansehen“ to inspect the saved owner costs, then „Zurück
zur Einzelabrechnung“ to return to the opener. „Zurück zur Auswahl“ returns to the
unit list and hides the unit amounts. The annual-statement list shows the sum
across all units. Reopening or reloading a statement restores its selection. Selection is scoped to user, organization, role and run.

The actual status is „Entwurf“, „Finalisiert“ or „Beschlossen am TT.MM.JJJJ“. A
finalized statement is immutable; only linking the accepted resolution identifies
its day and allocates the frozen unit assessment to the owners of that day.
The review and finalization preserve booked Hausgeld payments. Cancelling the
finalization confirmation leaves the draft and unit selection intact. An absent
plan directs an authorized writer to „Zu den Wirtschaftsplänen“, an absent
resolution to „Zum Beschluss“ and, if none is available, „Zu den Versammlungen“.
A refusal focuses the error and keeps the selected statement open. Reader accounts see results and the PDF
without writing controls. The mobile review stacks the table rows with labels.
See [the UI copy and behaviour](../../DESIGN.md#reviewing-a-selected-weg-unit-1406).

The selected review uses these labels and messages.

- „Abrechnungskontext“ contains „WEG-Objekt“, „Abrechnungszeitraum“, „Einheit“,
  „Eigentümer“ and „Status“. The list omits unit and owner and adds „Σ Abrechnungsspitze“ and „Aktion“. Without a unit number the button shows only the owner’s name. On a load, the status reads „Lade…“; after failure „Nicht verfügbar“.
- „Die Prüfung der Einzelabrechnung ändert keine gebuchten Zahlungen.“
  The selected unit's assessment reads „Abrechnungsspitze der Einheit (vorläufig)“ with
  „Guthaben“ or „Nachzahlung“ and the unsigned amount, or the resolution date as applicable.
  The received assessment, Hausgeld, special levy and payment rows each end in
  „ · {Name} · alle Einheiten“. The same scope appears on „Kostenaufstellung ·
  {Name} · alle Einheiten“. „Rücklage des Objekts“ shows „—“ for unit and owner and
  „Gespeicherte Positionen der Rücklage.“ above the reserve lines. For older owner
  lines without results the introduction reads „Gespeicherte Positionen“.
- „Eine Berechnung steht noch aus.“ or „Die gespeicherte Berechnung steht zur
  Prüfung bereit.“. „Noch nicht berechnet. Klicken Sie „Berechnen“.“ (writers),
  „Noch nicht berechnet. Bitte lassen Sie die Abrechnung berechnen.“ (readers).
  „Berechnen speichert die Berechnung im Entwurf. Finalisieren speichert sie
  unveränderbar (GoBD). Gebuchte Zahlungen bleiben unverändert.“ The finalization
  dialog reads „WEG-Jahresabrechnung finalisieren? Danach unveränderbar (GoBD).
  Gebuchte Zahlungen bleiben unverändert.“
- „Für diese Abrechnung fehlt der Wirtschaftsplan. Bitte zuerst einen finalisierten
  Wirtschaftsplan anlegen.“ The writer gets „Zu den Wirtschaftsplänen“. A blocked
  input directs the administrator to „Zu den Bankkonten“ or „Bestand prüfen“, and
  the data-basis refusal directs a writer to „Zur Datengrundlage“.
- „Es gibt noch keinen angenommenen Beschluss. Bitte erfassen Sie zuerst einen
  Beschluss der Eigentümerversammlung.“ The writer gets „Zu den Versammlungen“.
  „Der Beschlussbezug wird einmalig festgeschrieben. Die Kosten der Abrechnung und
  die Prüfsumme bleiben unverändert.“ For a statement with unit results additionally
  „Die Abrechnungsspitze der Einheit bleibt unverändert und wird den Eigentümern am
  Tag des Beschlusses zugeordnet.“
- „Nicht authentifiziert. Bitte melden Sie sich erneut an.“, „Kein Zugriff. Bitte
wenden Sie sich an die Verwaltung.“, „WEG-Abrechnungen konnten nicht geladen werden.“ or „WEG-Abrechnung konnte nicht
  geladen werden.“ followed by „Erneut laden“. „WEG-Abrechnung konnte nicht angelegt
  werden.“ is the creation fallback. Only 409 and 422 responses add
  „Bitte prüfen Sie die Eingaben und versuchen Sie es erneut.“
  „Datengrundlage konnte nicht gespeichert werden. Bitte erneut versuchen.“,
„Rücklagenbuch konnte nicht geladen werden.“, „Korrektur konnte nicht gespeichert
werden. Bitte erneut versuchen.“, „Korrektur konnte nicht geändert werden. Bitte erneut
versuchen.“, „Korrektur konnte nicht zurückgenommen werden. Bitte erneut versuchen.“,
„Aktion fehlgeschlagen. Bitte erneut versuchen.“ „Zahlenstand konnte nicht geladen
  werden. Bitte erneut versuchen.“ „Beschlüsse konnten nicht geladen werden. Bitte
  erneut laden.“ and „Bitte laden Sie die Abrechnung erneut.“

## Taking a correction back: deleting the correction draft (#1116)

On a finalized annual statement or asset report the card „Korrektur“ begins a correction (tick „Neuen Korrekturentwurf für diesen
Vorgang anlegen.“, then „Korrekturentwurf anlegen“; „Korrekturvorgang öffnen“ opens the draft). A correction begun by mistake is
deleted on the draft with „Entwurf löschen“, also after its data basis was confirmed and after it was calculated, and also when it
sits in an Abrechnungskreis. The browser asks „Den Korrekturentwurf der Abrechnung 01.01.2025 bis 31.12.2025 löschen? Die finalisierte
Abrechnung 01.01.2025 bis 31.12.2025 bleibt unverändert.“ (for an asset report „Den Korrekturentwurf des Vermögensberichts … löschen?
Der finalisierte Vermögensbericht … bleibt unverändert.“); on „OK“ the finalized statement opens with „Der Korrekturentwurf wurde
gelöscht.“ and its card offers „Korrekturentwurf anlegen“ again. Its figures, its PDF and its digest are as they were: nothing finalized
is rewritten, and the list of statements shows the year once, finalized, without a draft. A finalized statement shows no „Entwurf
löschen“.

A correction draft stays, and says why, when it has entries of its own in the reserve ledger or a payment names it
(„Entwürfe mit Buchungen können nicht gelöscht werden.“). With entries of its own it says how to go on and names only what the Rücklagenbuch offers on them, with the labels of its buttons (#1178):
„Dieser Korrekturentwurf hat eigene Einträge im Rücklagenbuch und kann nicht gelöscht werden. Wenn die Korrektur nicht gewollt ist, heben Sie
die Einträge im Rücklagenbuch mit „Korrektur zurücknehmen“ auf und finalisieren Sie danach den Korrekturentwurf.“ („Korrektur zurücknehmen“ is the
button of an Entnahmekorrektur and of a Sonstige Korrektur, „Korrektur ändern / löschen“ the one of a Zuführungskorrektur; a draft that has both
says „… mit „Korrektur zurücknehmen“ oder „Korrektur ändern / löschen“ auf …“.) The entries are
never deleted, and taking one back ([#1143](#taking-back-a-correction-of-a-draft-in-the-reserve-ledger-1143))
appends a counter-entry, which is one more entry of the same draft: „Entwurf löschen“ stays away also when every entry
was taken back, and the sentence then names finalizing only („… Finalisieren Sie den Korrekturentwurf.“). The way on is to take the entries back
and finalize the correction, which then shows the figures of the statement it corrects
(Hausgeld gezahlt and the reserve as the corrected statement shows them), and the year after finalizes. An entry that links a booked
payment cannot be taken back; such a draft is finalized with it, and the sentence says so („Die Verknüpfung einer gebuchten Zahlung kann nicht
zurückgenommen werden; der Korrekturentwurf kann nur mit ihr finalisiert werden.“), after the buttons of the other entries where they still offer
one. An ordinary draft (one that corrects no statement) keeps „Entwürfe mit
Rücklagenbuch-Einträgen können nicht gelöscht werden.“.
A finalized correction is never deleted („Nur nicht ersetzte Entwürfe können gelöscht werden.“); of a chain of corrections only the
newest member, a draft, goes, and the finalized correction before it stands again. In an Abrechnungskreis the member who deletes needs
the same right that begins a correction (`approve` on the statement it corrects). The year after a statement whose correction is a
draft cannot be finalized while the draft exists, so deleting a correction begun by mistake is the way to continue. An ordinary draft of
a first statement keeps its rule: once its data basis was confirmed or it was calculated it stays. Technical description:
[correction draft deletion](../m4-weg-abrechnung.md#deleting-the-correction-draft-of-a-weg-statement-1116).

## Payments in the annual settlement: the year they were received

The annual settlement counts what an owner paid in the year the money was received: the booked Hausgeld,
the separately booked reserve shares and the special levy payments whose **value date** (Wertstellung) lies
in the settlement period, whichever year and month the payment is assigned to ([M4 §2.4](../m4-weg-abrechnung.md#24-origin-of-expected-advances-booked-hausgeld-and-the-payment-amount),
ADR-0007 amendment of 2026-11-22). Hausgeld of December 2026 that arrives on 05.01.2027 is therefore
no payment of the 2026 statement („Hausgeld gezahlt“ 0,00 €, the arrears are the whole Soll) and counts in
the 2027 statement; Hausgeld of December 2025 that arrives on 05.01.2026 counts in 2026. A refund to the
owner reduces the payments of the year of its value date, a reversed payment and its Storno count in no
year. An owner who paid in the period belongs to its statement even without a unit in it: a seller who
pays an arrear after the year of the sale is credited in the year of the payment („Hausgeld-Soll laut
Wirtschaftsplan“ 0,00, „Hausgeld gezahlt“ the amount), a buyer who pays before his first year is credited in
the year of the payment, and the statement of the year of the sale or of the first year of ownership shows the
arrears as they stood in it. Each Hausgeld and levy payment is therefore credited in exactly one statement and
consecutive statements of engine `m4.12.0` or later add up to exactly what was received. A separately paid
reserve share counts only up to the Soll still unpaid by Hausgeld, except for a payer who holds no unit in the
period but owned one of the Abrechnungskreis at another time (engine `m4.17.0`, owner decision on #917): the seller
who pays a reserve share after the year of the sale and the buyer who pays one before his first year are credited it in
full in the year of the payment, with „Hausgeld-Soll laut Wirtschaftsplan“ 0,00, and the PDF source note of that owner
says so („Bei einem Eigentümer ohne Einheit im Abrechnungszeitraum zählen gesondert gebuchte Rücklagenzahlungen voll …“).
The credited amount leaves the reserve, so the payment counts once: unit sold on 30.06.2025, 1.000,00 € of reserve share
for June 2025 received on 10.01.2026: the 2025 statement keeps the arrears, the 2026 statement credits her 1.000,00 €
(„Rückstand / Guthaben aus Hausgeld“ −1.000,00 €), and the Rücklagenbuch of 2026 shows her payment of 1.000,00 € and its
correction of −1.000,00 € („Rücklagenanteil in der Abrechnung dem Eigentümer ohne Einheit gutgeschrieben“): „Zuführung“
0,00 € and an unchanged balance, the 1.000,00 € of the bank statement once. An owner who holds a unit in the period keeps
the cap, also one whose dated Soll is 0,00 (a buyer after the last due date), and a person who never owned a unit of the
Abrechnungskreis is credited nothing: his reserve payment stays in the reserve and his line carries the notice „Bitte
prüfen Sie die Eigentümerzuordnung“. A unit of another Abrechnungskreis of the property makes nobody a unit holder here.
After a year finalized by the assigned month (below) a reserve share that the finalized year counted above its cover
is credited by neither year and stays in the reserve; one that it could not count or never saw (received in it for a
later month, or booked after its finalization) is credited by the next statement and taken out of the reserve by a
correction row of the Rücklagenbuch of the next year („Nachträgliche Buchungen zum abgeschlossenen Jahr“, −1.000,00 € for
1.000,00 €): 6.000,00 € of Hausgeld and 1.000,00 € of reserve share credited, 0,00 € in the reserve, the 7.000,00 € of the
bank once. A reserve share that is reversed after the finalization of that year is taken back from the payer by what the
finalized year credited of it (what its cover took: nothing, a part or the whole share), not by the share: 6.000,00 € of
Hausgeld paid in full credited 6.000,00 € and the next year credits 0,00 €, 5.400,00 € of Hausgeld credited 6.000,00 € and
the next year −600,00 €, and the Rücklagenbuch of the next year takes the share out once, adding no row. What the payer
pays in the next year is credited to her and leaves the reserve whatever the take-back nets against it: with 5.000,00 € of
Hausgeld and a new share of 400,00 € the next year credits −600,00 € and the reserve closes at 0,00 €. If the finalized
year is of an engine before `m4.4.0`, the statement of the next year is refused until that
year is corrected, and the Rücklagenbuch shows what it showed before. Payments stay with the owner who paid.
The Hausgeld account of a unit (Mietkonto), owner dunning and „Hausgeld buchen“ use the month credited on the unit, including the single open levy month described below, so the account
can show a payment for December that the statement counts in January. The page and PDF of a statement
computed by engine `m4.12.0` or later say „nach Wertstellung“; a draft follows at its next calculation, a
finalized statement and its PDF stay as they were.

### The year end after a statement that counted by the assigned month (#907)

Statements finalized by the engines `m4.4.0` to `m4.11.0` credited a payment in the year of its **assigned month** and
stay as they were. The first statement after such a year (engine `m4.16.0`, owner decision on #907) makes each payment
count once over both years, so that the two years together match the bank statement: a payment received in the new year
that the finalized year already credited is left out, and a payment received in the finalized year that it did not credit
and that is assigned to a month after it is caught up, whichever later month that is. What the finalized year credited is
what it could read when it was finalized: a payment booked later is no part of it, and a reversal booked later does not
undo it. Hausgeld of December 2025 received on 05.01.2026 was credited 600,00 € in the 2025 statement and is not credited
again in 2026; Hausgeld of January 2026 received on 28.12.2025 was credited in neither and is credited 600,00 € in 2026.
Reserve shares and special levy payments follow the same rule. The source note of the new statement names the year before
in one sentence („Die Abrechnung für den vorherigen Zeitraum … zählte Zahlungen nach dem zugeordneten Monat …“), whether or
not a payment was carried over, and the payer of a payment is listed even without a unit in the year (Hausgeld-Soll 0,00)
unless the finalized year credited all of the payer's payments, which leaves the payer nothing to settle.
The rule needs the previous year finalized, not superseded and of the same accounting scope. „Berechnen“ is refused when
the result could only be guessed, and only where a payment of the new statement needs what an older statement credited
(#1118): a statement of an engine before `m4.4.0` or without an engine version
(`weg_previous_year_payments_unknown`), and a statement whose frozen paid Hausgeld or levy payments of an owner differ
from what the booked payments make of them at its finalization (`weg_previous_year_payments_mismatch`, with the period named
and the German message); correct that statement and calculate again. The draft page opens all the same and shows that
message in its error card (a statement that needs a late Sonderzahlung of a year before `m4.10.0`, or the parts of a reserve share that
its reserve bookings split otherwise than its payment overview, or a late booking of several payments in one amount, or a pair whose
other half is still open (#1119), is named by `weg_older_statement_correction_required`, with „Korrekturentwurf öffnen“ where that year
has a correction draft). A payment such a statement does not count is held at
0,00 there and refuses nothing. A payment received in the finalized year that
the finalized year could not count, because it was booked only after its finalization, is credited in the new year whatever
month it is assigned to (Hausgeld of November 2025 received on 20.11.2025 and booked on 01.03.2026 is credited 600,00 € in
2026), and a payment the finalized year credited and that is reversed after its finalization is taken back in the new year
(a negative paid Hausgeld of 600,00 € when it is not booked again, 0,00 € when it is booked again, for any month).
Known limits: correct the new year too if the previous year is corrected after the new year is finalized. The years after
the new year count by value date alone; since #1118 a payment booked after the finalization of its year is credited once by
the first later period without a finalized statement (`carried`), and the Storno of a payment that a finalized statement
credited is taken back in the year of its booking day in Europe/Berlin (`taken_back`), whichever year it is, and not again by
the correction of either year ([m4-weg-abrechnung.md](../m4-weg-abrechnung.md) §2.4). A statement of any engine before `m4.12.0`
that froze a roster (counted by the assigned month from `m4.4.0` to `m4.11.x`, and just so before `m4.4.0`, where the paid figure could
be typed in, or without an engine version) credited only the owners on its roster: the payment of a buyer who holds the unit from the next year (Hausgeld of 600,00 € dated
20.12.2025 and booked before 2025 was finalized with the seller on its roster only) was counted by that year and credited to nobody, so
since #1164 the first later period without a finalized statement credits it once (2026 shows 600,00 € for him and names 2025, below;
the sum over all years is the bank's 600,00 €), and the correction of 2025 shows him nothing of it. Where a year after it was finalized
without the payment, the first period after that carries it; where 2026 was finalized by an earlier build without the payment (an
instance that ran `m4.19.0` before #1164), the draft of the correction of 2025 and the draft of 2027 both show the 600,00 €, the one
finalized first keeps it and the other shows 0,00 €, so the sum stays the bank's. A payment of such an owner that is returned nets with its Storno in the
statement that carries it (0,00 € for him), no year takes it back, and the same holds for a refund to him, a Rücklagenanteil and a
Sonderumlage of a year with a levy block (a year before `m4.10.0` closes every Sonderzahlung of its period, as before). The statement that takes a credit back says so (#1121, from engine `m4.19.0`): the page and the PDF of the Jahresabrechnung
of the year of the Storno list under „Zurückgenommene Gutschriften“ one line for each payment taken back, for example „Hausgeld,
Zahlung vom 01.12.2025: gutgeschrieben in der Abrechnung 01.01.2025 bis 31.12.2025, storniert am 10.02.2026, zurückgenommen 600,00 €“ (the
value date of the payment, the period of the statement that credited it, the day of the Storno in Europe/Berlin and the amount the
Storno took back: for a Rücklagenanteil what the cover of the credited year took of it, for a Sonderumlage its levy; two or more
crediting statements are named in period order). Only the take-back of a credit has a line: the Storno of a refund (an outgoing
payment) gives back what the refund of the earlier year charged the owner, so the statement of the Storno shows no credit line for it
(its own paragraph is below), and its figures are what they are (a refund of 200,00 € on 05.12.2025 reversed on 11.02.2026 raises the
paid Hausgeld of 2026 by 200,00 €).
A statement finalized by an older program version names no credit, and its page and PDF are as they were. The statement that credits a
payment, or the part of a payment, that the finalized statement of its year does not contain (booked after it was finalized, left to a
later year by its engine, credited to nobody because its payer is not on the roster of a statement of an engine before `m4.12.0`, or held by it only in
part) says so too (#1122, from engine `m4.19.0`): the page and the PDF of the
Jahresabrechnung that carries it list under „Nachträglich gebuchte Zahlungen“ one line for each such payment, for example „Hausgeld,
Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 €“ (the value date of the payment, the period of
the statement that was already closed, always the statement that closed the year and never one of its corrections, and the amount this
statement counts of the payment: for a Rücklagenanteil all that it counts of it, also where the Hausgeld Soll leaves nothing for it to
cover, for a Sonderumlage its levy). Where the closed statement holds the payment in part, the line shows only the rest, never the amount
of the whole payment: a Hausgeld payment of 1.200,00 € dated 15.06.2025 and assigned to the whole year, in a fiscal year that ended on
30.06.2025 and was finalized by an engine that counts by the assigned month, is held by that statement for 600,00 € (6 of 12 months), and
the next statement shows „Hausgeld, Zahlung vom 15.06.2025 (Abrechnung 01.01.2025 bis 30.06.2025 bereits abgeschlossen): 600,00 €“. The
closed statement does not change, and a correction of the year that carried the payment names the
same closed year, also where a later year has taken the payment back by a Storno (the correction keeps the payment, and its figure and
its line stay as they were); a correction of the closed year counts of the payment what that statement counted of it and no more (600,00 €
in the example), and names no year. A refund booked late counts negative in the statement that carries
it and is one more line of the same list, with „Rückzahlung“ for „Zahlung“ and the amount negative with a minus sign, for example
„Hausgeld, Rückzahlung vom 20.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): −100,00 €“ (#1260; the date is the value
date of the refund; a refund of 100,00 € dated 20.12.2025 and booked after 2025 was finalized makes „Hausgeld gezahlt“ of the next
statement 100,00 € lower than without it). A refund that a finalized year charged and that is reversed later is given back by the
statement of the year of the Storno, which says so under „Zurückgenommene Rückzahlungen“ after the credits taken back, for example
„Hausgeld, Rückzahlung vom 10.11.2026, storniert am 14.02.2027, wieder gutgeschrieben 100,00 €“ (the value date of the refund, the day of the
Storno and the amount given back; „Hausgeld gezahlt“ of that statement is 100,00 € higher than without the Storno). A payment that is booked
late and reversed before the statement is finalized nets and has none. A statement finalized by an older program version has no such
line, a `carried` payment of the #907 transition included, and neither has a statement finalized before the refund lines existed. A user who may read one scope only reads the statements of that scope alone when it is not a whole-property WEG
scope; for a whole-property WEG scope every scope of the property must be readable to the user, else „Rücklagenabrechnung nicht
gefunden.“ (404). Nothing is needed on an installation without a finalized
statement of those engines (a new installation has none); the following years count by value date alone.

## A year is finalized after the correction of the year before (#1117)

„Korrekturentwurf anlegen“ on a finalized Jahresabrechnung or Vermögensbericht starts a correction while the finalized
statement stays in force. Until that draft is finalized or deleted, the next year calculates on the closing balance of the
year as it was finalized, but „Finalisieren“ of that next year (a Jahresabrechnung, a correction of it or a Vermögensbericht)
is refused: „Diese Abrechnung kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis
31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diese Abrechnung schon jetzt.“ (a Vermögensbericht: „Dieser
Vermögensbericht kann erst finalisiert werden, …“, and „des Vermögensberichts“ where the year before is one). The page
shows the text with „Korrekturentwurf öffnen“, which leads to the draft. Finalize the correction, and the next year opens
with its closing balance (a reserve that the correction changed from 0,00 € to 500,00 € opens at 500,00 €); or delete the
draft („Entwurf löschen“, [#1116](#taking-a-correction-back-deleting-the-correction-draft-1116)), and the next year finalizes
with the closing balance of the year as it was. A draft with entries of its own in the reserve ledger is not deleted (it says „Dieser Korrekturentwurf hat eigene Einträge im
Rücklagenbuch und kann nicht gelöscht werden.“ and names the buttons that the Rücklagenbuch offers on those entries, #1178), and neither is a draft that a payment or an allocation correction names; then only finalizing the correction lifts the
refusal, also after the entries were taken back („Korrektur zurücknehmen“, [below](#taking-back-a-correction-of-a-draft-in-the-reserve-ledger-1143)). „Berechnen“
is never refused, so the figures can be looked at meanwhile. The year before is the statement whose closing balance the reserve
starts with, in whichever Abrechnungskreis of the whole property it lies; a Teil-Abrechnungskreis with its own reserve
waits only for a draft of its own reserve. A year that was finalized before the refusal existed, while the correction of the
year before was a draft, is neither refused nor changed.

## A Vermögensbericht is finalized after the correction of its own period (#1139)

A Vermögensbericht shows the reserve of the Jahresabrechnung of its period, a copy of the ledger of the statement that stands.
While that Jahresabrechnung has a correction draft („Korrekturentwurf anlegen“, not yet finalized or deleted), the statement that
stands is the one as it was finalized, so „Finalisieren“ of the Vermögensbericht of that period (or of a correction of it) is
refused: „Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis
31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht schon jetzt.“ The page shows the text with
„Korrekturentwurf öffnen“, which leads to the draft. „Berechnen“ is never refused and shows the reserve of the statement that
stands (Endbestand 0,00 €). Finalize the correction, and the Vermögensbericht calculates with the corrected reserve (Endbestand
500,00 € where the correction changed it from 0,00 € to 500,00 €) and finalizes; or delete the draft („Entwurf löschen“,
[#1116](#taking-a-correction-back-deleting-the-correction-draft-1116)), and it finalizes with Endbestand 0,00 € while the
Jahresabrechnung 2025 still shows what it was finalized with. A draft with entries of its own in the reserve ledger is not deleted;
then only finalizing the correction lifts the refusal. A Vermögensbericht of a period without a Jahresabrechnung is refused only for
the year before (the sentence of [#1117](#a-year-is-finalized-after-the-correction-of-the-year-before-1117)); a draft in another
Abrechnungskreis, of another period or of another property refuses nothing. A Vermögensbericht that was finalized before the
correction draft existed is neither refused nor changed.

## The Kontostand of a Vermögensbericht draft is shown again after a reload (#1155)

„Vermögenswerte erfassen“ of a Vermögensbericht draft has one field „Kontostand · <Konto>“ per bank account of the property. What
was saved with „Datengrundlage speichern“ comes back with the draft: after a reload each field shows the balance as saved, in
German notation (12.345,67 saved reads „12.345,67“, 0,00 reads „0,00“, a negative balance „-250,00“). The draft answers with the
Kontostand of the last saved Datengrundlage of that draft only (`saved_bank_balances` of `GET /api/weg-settlements/{id}`; a
draft of another year or Abrechnungskreis keeps its own, a finalized report answers with none). An account with no saved
balance stays empty (placeholder „Unbekannt“), never 0,00.

Every account needs its Kontostand, also 0,00 for an empty account. „Berechnen“, „Finalisieren“ and „Datengrundlage speichern“
send nothing while one is empty and name the account at its field: „Kontostand · Girokonto: Bitte den Kontostand zum Stichtag
eingeben, bei einem leeren Konto 0,00.“ Only the Kontostand is returned with the draft; the other typed values of the form
(Rücklage Anfangsbestand, Forderungen, Verbindlichkeiten) are still entered again after a reload (#606).

## The Hausgeld account of a unit: one claim, one account (#1125)

Under the owner decision of 2026-12-01 the co-owners of a unit are one party: the unit owes its Hausgeld once, and
nobody pays a share. „Mietkonto“ → „Einheit (Hausgeld)“ shows that account for one unit: choose „Einheit *“
(„<WEG-Objekt> · Einheit <Nummer>“), the Wirtschaftsplan of its WEG-Objekt (for the Soll) and the period, then „Abrufen“.
The line „Eigentümer im Zeitraum“ names the owners, with dates where they change, and a claim whose due date falls in a gap
of the ownership history is marked „Eigentümer unbekannt“ (fix the history under „Eigentum“; no payment settles such a claim).

Every booked owner payment is credited to units by one rule, so book it as it was paid:

- A payment that names its unit („Einheit“ on the payment or on the split line, which „Vorschlag übernehmen“ fills for a
  suggestion that names its unit) is credited in full to that unit.
- A payment without a unit is credited to the units its payer owes in the month of the payment, in proportion to what he owes
  on each: Bernd owes 20,00 € on unit 2 and 20,00 € on unit 3, so his 40,00 € for March give 20,00 € each, and 60,00 € give
  30,00 € each (the weight is what he owes, not what he paid). A late Sonderzahlung with no levy due in its month uses
  the payer's own levies due by the value date on each unit. With a complete period the split stays
  as before, deducting earlier Sonderzahlungen with a period. Without a complete period deduct only
  earlier Sonderzahlungen assigned to a levy month the payer owes or applied to a levy before
  settling refunds. Ignore leftover credit, Hausgeld payments and refunds without a year for this split.
  If there are no weights, the split follows the units’ MEA.
- Fill both „Periode Jahr“ and „Periode Monat“ to assign a payment. For a Sonderzahlung without a
  unit or a levy in that month, the only open levy month the payer owes on a unit at the value date
  gets its share. With zero or several open months the booked month stands.
- Leave either period field blank and each unit's share first repays open refunds without a year
  of the same type owed by the payer (the refund's debtors) in that accounting scope. A refund
  after the account's reference date takes nothing yet. A receipt can predate the refund or fall
  in another year. First count the group's overpayments on assigned charges across the unit's plans
  and levies. Then use spare money, then money that paid a claim. For each, use the same group first
  and the earliest receipts first. Without a plan a notice can still show the refund open by the
  missing overpayment, but the same levies remain paid. The account page shows overpayments separately.
  A claim reopens the day after a refund. An outgoing payment with a period counts in the total
  regardless of the reference date and moves money on its value date for interest.
- For example, Hausgeld of 400,00 € is due on 6 March. You refund 50,00 € on 10 March and receive 50,00 €
  without a period on 18 March. At 9 March, March shows 350,00 € open. At 20 March the refund
  is settled and the full 400,00 € of Hausgeld stays open.
- If January and February Hausgeld of 100,00 € each were due on the sixth and paid without a period
  on the tenth, a 100,00 € refund without a year on 01.12.2026 reopens February on 02.12.
  At 31.12.2026 the notice demands 100,00 € for February and 0,57 € interest at 6,27 %.
  Only 7–9 February and 2–31 December count.
- Only the rest pays the oldest open instalment or levy the payer owes on that unit. Only claims due by
  the value date count. Hausgeld comes before a levy due on the same day. Payments naming a month count
  first, even if booked later. Each instalment or levy shows the amount paid in the month it was due.
- For two open levies of 200,00 € each, 400,00 € settles both. With 150,00 € the older levy still shows
  50,00 € open. With 500,00 € the remaining 100,00 € appears separately as „Offen“ −100,00 €.
  A seller's receipt cannot settle a claim owed only by the buyer.
- The Storno of a payment takes back exactly what the payment was credited to each unit.

The deadline monitor counts an overdue month of a unit once, however many co-owners it has. „Hausgeld buchen“ offers one row per
unit and month (#1126): its amount is what the account of the unit still has open for the month, and the full amount comes from
one of the owners of the unit on its due date, chosen as „Zahler“. Choose „Einheit“ and „Zahler“, tick the months that were paid
and book them: the payments name the unit, so the account of the unit shows the months paid and the booking never offers them
again. A co-owner who is not a debtor of the month is refused („<Name> schuldet das Hausgeld der Einheit <Nummer> für <Monat>
nicht.“), and a month whose due date falls in a gap of the ownership history is marked „Eigentümer unbekannt“ and cannot be
booked until the ownership is corrected. Payments booked per owner before are credited by their own Soll and make a month booked
for the units they paid, so nothing has to be entered again. Dunning works per unit since #1127; the annual settlement still works per
owner (part E of #1051).

## Taking back a correction of a draft in the reserve ledger (#1143)

In the Rücklagenbuch of a draft („Korrektur erfassen“), also of the correction draft of a finalized statement, a correction of
the draft's own can be taken back while the draft is a draft; nothing is deleted. Each row of an Entnahmekorrektur and of a Sonstige Korrektur
that the draft can take back offers „Korrektur zurücknehmen“, each Zuführungskorrektur „Korrektur ändern / löschen“; no other row
offers an action: not an entry of the statement the correction draft corrects (it was finalized with that statement and is listed
in its frozen Rücklagenbuch), not the Anfangsbestand, not the link of a booked payment („Finanzierte Entnahme verknüpfen“, „Gebuchte
Zuführung“), not a counter-entry. The dialog „Korrektur zurücknehmen“ says „Die Korrektur bleibt im Rücklagenbuch sichtbar. Eine
Gegenbuchung in gleicher Höhe mit Ihrer Begründung hebt sie auf.“ and asks for the Begründung („Zurücknehmen“, „Abbrechen“; a refusal
shows its sentence in the dialog and keeps the reason). The ledger then shows one more row, „Rücknahme einer Entnahmekorrektur“ or
„Rücknahme einer sonstigen Korrektur“ over the negated amount, and the original row says „Zurückgenommen“; the Endbestand is what it
was before the entry. With the Kostenbeleg of 1.000,00 € and an Entnahmekorrektur of 100,00 €, a Sonstige Korrektur of −50,00 € and one of 30,00 € on the
Rücklagenbuch of a correction draft that closes at 0,00 €: Endbestand −120,00 €; taking back the −50,00 € gives −70,00 €; the Entnahmekorrektur
is refused („Die Rücknahme ist nicht möglich: Die positiven Korrekturen des Belegs (30,00 €) übersteigen die verbleibenden Entnahmen.
Bitte nehmen Sie zuerst diese Korrekturen zurück.“), because it would leave the receipt with negative withdrawals; take back the 30,00 € (−100,00 €)
and then the Entnahmekorrektur: 0,00 €, Entnahmen 0,00 €, Sonstige Korrekturen 0,00 €, all six rows listed. A correction draft that has
entries of its own, also taken back, is not deleted (its page keeps the sentence „Dieser Korrekturentwurf hat eigene Einträge im
Rücklagenbuch und kann nicht gelöscht werden. Finalisieren Sie den Korrekturentwurf.“ and offers no „Entwurf löschen“): „Berechnen“, „Finalisieren“, and the correction shows the figures of the statement it corrects, its Rücklagenbuch listing each entry with its take-back; the
year after opens from it. The right is the one that „Korrektur erfassen“ asks for. The technical rule is in the
[reserve ledger rules](../m4-weg-abrechnung.md#maintenance-reserve-ledger-36).

„Korrektur zurücknehmen“ on a positive Sonstige Korrektur uses the largest of three limits.
G is the current countable gross amount of the Kostenbeleg, or zero. For H, look at funding at each
earlier step, capped at the withdrawals, negative corrections and payouts present then that still stand
today, and take the highest result.
Z is what the settled books hold: payouts and the entries of finalized statements, without any entry of a draft and
without a payout that only a draft links; it counts only up to the larger of G and the gross amount of the item the
adjustment names.
If a later withdrawal used up the room, the message can read „Die Rücknahme ist nicht möglich: Sie würde die Entnahmen dieses Kostenbelegs um 400,00 € erhöhen; zulässig sind noch höchstens 0,00 €.“
Take back that later withdrawal first. With a withdrawal of 100,00 € and an adjustment of +30,00 €,
even after a reduction of the Kostenbeleg to 80,00 €, take back the adjustment to restore 100,00 €
and then the withdrawal to return to 0,00 €. Take back a later withdrawal before an earlier one.

## Hausgeld after a sale: the owner on the due date owes the installment

An installment of the monthly Hausgeld is owed in full by whoever owns the unit on its due date; nothing is
split by days (#898, owner decisions on #788). The Hausgeld account of a unit, owner dunning, the Fristen monitor, „Hausgeld
buchen“ and the annual settlement's Hausgeld-Soll read the same dated charges, so they agree. With Hausgeld of
400,00 € due on the 1st, Karl owner until 15.07.2026 and Lena from 16.07.2026, Karl owes January to July (July is
due on 01.07.2026) and Lena August to December (August is due on Monday 03.08.2026, the 1st is a Saturday): Karl's
Soll is 2.800,00 €, Lena's 2.000,00 €. A change on the due date itself gives that month to the buyer, a change
on the day after it leaves it with the seller.

The due date lies inside the plan's period. A plan that begins after the due day of its first month has its first
installment due on the plan's first day, moved to the next working day when that is a Saturday, a Sunday or a
public holiday of the property's state (plan 15.07.–10.09.2026: July is due on 15.07.); a plan that ends before the
due day of its last month has that installment due on its last day (due day 25, plan ending 10.09.: due on
10.09.). The owner on that day owes it. The buyer of a unit sold before a plan began owes every installment of it,
the seller nothing.

A payment stays with the owner who paid: Lena paying 400,00 € for July is a credit on her account, Karl's July
stays open, and nothing moves between them. A draft owner dunning notice for a unit (#1127) written before a sale or an ownership correction is refused at issue
(409 `dunning_unit_owners_changed`) when its months are now owed by more than one group of owners (a draft names the owners
of the unit on the due days as they are recorded now, so a correction that moves all its months to other owners re-addresses it
and changes no amount), and a draft of an
accounting scope (its economic plan is recorded with it) is refused (409 `dunning_hausgeld_moved`) when the Soll of one of
its Hausgeld months differs from what the unit is now charged for that month; delete the draft and create the notice again. Issued
notices stay as they are. The Wirtschaftsplan PDF prints no due dates and does not change; statements finalized
under engine `m4.12.0` or earlier keep their figures, digest and PDF
([M4 §2.4a](../m4-weg-abrechnung.md#24a-booking-the-monthly-hausgeld-from-the-finalized-plan-186),
[§5.3a](../m4-weg-abrechnung.md#53a-plans-shorter-than-twelve-months-602)).

## The Abrechnungsspitze after a sale: one amount per unit for the owner on the key date

The Abrechnungsspitze of the annual settlement is one amount for each unit: its costs plus its planned reserve
minus the Hausgeld Soll of the unit (all its owners together) minus its Sonderumlage Soll (#899, owner decisions on
#788). It goes to the owners of the unit on the **key date**, the last day of the statement year, co-owners by their
shares on that day; it is not split between seller and buyer by their days. Until a resolution is linked to the
statement the Spitze is called provisional, and the Einzelabrechnung names the key date: „Einheit 1: Eigentümer am
31.12.2026“. Example: Anna owns unit 1 until 30.06.2026 and Bernd from 01.07.2026, the plan is 12.000,00 €, each
paid 6 × 1.000,00 €. With costs of 13.500,00 € Bernd's Einzelabrechnung shows the Spitze of unit 1, +1.500,00 € provisional, and a Zahlbetrag of
1.500,00 €; Anna's shows no Spitze, a Hausgeld-Soll of 6.000,00 €, 6.000,00 € gezahlt and a Zahlbetrag of 0,00 €, and
says that on 31.12.2026 another owner owns the unit. Costs of 10.800,00 € give Bernd a Guthaben of −1.200,00 €, costs of
12.000,00 € nothing (before engine `m4.14.0`: +694,52 € and +805,48 €, −644,38 € and −555,62 €).

Each owner keeps their own Hausgeld block: the Soll of their time, what they paid, arrears or credit, and their
Sonderumlage block, so a seller's late payment is credited to the seller only. The Zahlbetrag is the Spitzen received
plus the owner's own arrears or credit plus their own Sonderumlage balance; an owner of several units receives one
Spitze per unit. A statement finalized by engine `m4.13.0` or earlier keeps its figures, digest and PDF with the
Spitze split by days; open drafts take the new rule at their next calculation. Engine `m4.14.0` should be
in use before a statement of a year with a sale is finalized
([M4 §2.1](../m4-weg-abrechnung.md#21-what-the-settlement-balance-is-legally-post-wemog--28-ii-weg),
[ADR 0007](../adr/0007-weg-settlement-balance-and-economic-plan.md)).

### The Spitze goes to the owners on the day of the resolution

Finalize the statement first, then link the accepted resolution of the owners' meeting once
(„Beschluss der Eigentümerversammlung“ on the statement page, „Beschluss zuordnen“; #900). With the link the Spitze of
each unit goes to the unit's owners **on the day of the resolution** (the date of its Beschluss-Sammlung entry, else of
its meeting) instead of the owners of the key date, and the Einzelabrechnung says „Einheit 1: Eigentümer am 20.04.2027“
and „beschlossen am 20.04.2027“ (#901). Example: Anna owns unit 1 until 30.06.2026, Bernd from 01.07.2026, ends his
ownership on 28.02.2027 („Eigentum beenden“), and Clara Roth owns it from 01.03.2027; the meeting of 20.04.2027 resolves
the 2026 statement with a Spitze of 1.500,00 € for the unit. Clara's Einzelabrechnung shows the Spitze of unit 1 as
1.500,00 € and a Zahlbetrag of 1.500,00 €, without Hausgeld figures of 2026 (the statement has none for her); Bernd's and
Anna's show no Spitze but keep their own Hausgeld blocks, and Bernd's Zahlbetrag no longer includes the Spitze.

Enter the new owner **before** linking: the owners of the day are read from the unit's Eigentumshistorie when the
link is made and frozen with it. Without an owner who has a name on that day the link is refused („Für Einheit 1 fehlt
ein Eigentümer mit Namen am 20.04.2027. Bitte tragen Sie den Eigentümer in der Eigentümer-Historie der Einheit ein und
ordnen Sie den Beschluss danach zu.“) and nothing changes; co-owner shares that add up to neither 1 nor 100 are refused
with the unit's number. A correction of the ownership history after the link moves nothing; a correction run of the
statement links its own resolution. Statements finalized by an engine before `m4.14.0`, and links made before migration
0218, keep the owners of their key date and their layout. The recipients (name and share) are retained with the statement
like the addressees of a dated document: the person of a recipient cannot be erased while the statement is retained
([M4 §2.2](../m4-weg-abrechnung.md#22-what-the-annual-settlement-discloses-per-owner)).

## Costs in the annual settlement: the year they were paid

A cost belongs to the year in which it was **paid**, whatever its service period (#903, engine `m4.15.0`, owner decisions
on #787 and #903); only heating and hot water (`Heizung zentral`, `Warmwasser zentral`) follow their consumption period by
days. Example: building insurance 3.650,00 € for 01.07.2024–30.06.2025 paid on 15.07.2024 is charged 3.650,00 € in 2024
and 0,00 € in 2025; heating 7.665,00 € for 01.10.2024–30.09.2025 is charged 1.932,00 € in 2024 (92 days) and 5.733,00 € in
2025 (273 days). Each cost line names its payment: „gezahlt am 15.07.2024“, and for a part payment „(Zahlung 500,00 € von
1.200,00 €)“.

- **Proof of payment.** An outgoing bank line of a community account (Girokonto or Rücklagenkonto of the statement's
  accounting scope, never a Kautionskonto) that is assigned to the cost under „Bankkonten“. Its value date decides the year;
  a corrected cost keeps the lines assigned to its predecessors. A reserve payout (`RUECKLAGENENTNAHME`) is a transfer that tops up
  the current account, not a payment of the cost: the supplier's payment from the current account is the proof, and the
  reserve financing of the repair is deducted from it (ADR-0013).
- **Unknown is not zero.** „Berechnen“ and „Finalisieren“ refuse, in German, while an outgoing bank line of the year on a
  community account is still „Neu“, and for every cost invoiced up to the end of the year that is not fully proven by bank
  lines. The refusal names the invoice; its card „Zahlung der Kosten klären“ offers, per cost, „Gezahlt am Datum“
  (date and community account) or „Im Abrechnungsjahr nicht gezahlt“. The declaration covers the whole open
  amount of the cost, is saved with „Datengrundlage bestätigen“ and counts only for this statement; a payment dated after
  the year, or „nicht gezahlt“, charges nothing in this year, and the same cost is asked again in the next year. A payment
  dated before the year is refused in German: it belongs to the statement of the year it was paid in; assign its bank line
  instead.
- **Finalized statements** keep their figures, hash and PDF. A cost chain that a finalized statement charged by days
  keeps the day share for its remaining days: after 1.840,00 € in 2024 the insurance above charges 1.810,00 € in 2025, and a
  correction of 2024 afterwards charges 1.840,00 € again. Drafts follow the new rule at their next calculation. A payment above
  what finalized statements left of a cost refuses the calculation, naming the cost (for example a payment declared in a
  finalized year and its real bank line assigned afterwards).
- **A payment of an already finalized year that was not charged there** is charged once by the next statement, with its own
  date in the note: insurance 1.200,00 € for 2025 paid on 15.12.2024 while 2024 was finalized without it adds 1.200,00 € to 2025
  („gezahlt am 15.12.2024“). A bank line of a year that no finalized statement closed is charged by the statement of that year.
- **The statement that caught a payment up keeps it.** A bank line of a closed year that a later statement charged stays with
  that statement, whatever is corrected: the correction of a year before it, also of the year of the line, calculates and
  finalizes and charges 0,00 € for that line, because the statement in force already charges it, so the cost cap does not refuse
  it (#1039). The corrected later statement takes the line again as long as no statement before it charges it. At every moment
  the statements in force charge each bank line once and a cost never above its amount, in any order of corrections.
  Example: Gartenpflege 1.200,00 € paid on 28.12.2023, its bank line assigned after 2023 and 2024 were finalized without it, so
  2025 charged it („gezahlt am 28.12.2023“). The correction of 2024 charges 0,00 € and can be finalized; 2025 is not corrected for
  it: 0,00 + 0,00 + 1.200,00 = 1.200,00 €. A line that is assigned after the later statement was finalized is charged by the
  next correction of a year that closed before it (1.200,00 € by the corrected 2024), and the corrected 2025 then finds it
  charged. The reserve financing is deducted once, by the statement that charges the line (400,00 € of the 1.200,00 € by 2025).
  A statement finalized from #1343 on keeps the bank lines it charged, so a line assigned later never takes the place of one
  of them: Gartenpflege 200,00 €, 60,00 € of 01.05.2023 caught up by 2025, then 140,00 € of 14.06.2024 assigned after 2025 was
  finalized. The corrections show 2023 0,00 € and 2024 140,00 € („gezahlt am 14.06.2024 (Zahlung 140,00 € von 200,00 €)“), and
  2025 keeps 60,00 €, in either order.
- **A cost that a statement finalized before #1343 charged** (every release up to v0.5.1) is read as before: that statement
  recorded only its sums, so the corrections and later statements of the cost record no lines either and charge by the sums.
  What remains is the old behaviour: in the example above with 2025 finalized before #1343, the correction of 2023 charges the
  60,00 € a second time, and a note „gezahlt am“ can name an older line than the one paid. Where that statement is the only
  statement in force that shows the cost, correct it first: its correction records its lines (in the example the corrected 2025
  catches up both lines, 200,00 €, and the corrections of 2023 and 2024 then charge 0,00 €), and from then on each line counts
  once in every order of corrections. Where two or more such statements show the cost, no order of corrections avoids it; that
  is an open question on #1343.

## Co-owner shares in the Wirtschaftsplan and the annual settlement

Enter the „MEA-Anteil“ of every co-owner of a unit in the unit's Eigentumshistorie as a fraction
(0,5 / 0,5) or as percent (50 / 50); the annual settlement divides the unit's share among the
owners active on the same days by these values as ratios, span by span when an owner joins or
leaves during the year. A sole owner needs no share, or 1 or 100: if the only owner on the last day of the
statement year has any other share (Dora's row ended on 30.11. and Carla alone keeps her 50), „Berechnen“ and
„Finalisieren“ stop with a „Fehler“ naming the unit, the owner and the days („Laut Eigentümer-Historie ist
Carla Clever vom 01.12.2026 bis zum Stichtag 31.12.2026 der einzige Eigentümer von Einheit 2, der MEA-Anteil
ist aber mit 50 eingetragen statt leer, 1 oder 100. …“); enter the missing co-owner, or end the entry of the
owner left on the day before the change and enter the owner again from the change without a share or with 100
(for a share that was wrong from the start, „Korrigieren“ is right). A gap earlier in the year changes nothing. If the active shares of a unit add up to
neither 1 nor 100 (0,6 and 0,3, or three times 33,33), „Berechnen“ and „Finalisieren“ stop with a
„Fehler“ naming the unit and the period („Die Miteigentumsanteile der Eigentümer von Einheit 2
ergeben vom 01.01.2026 bis 31.12.2026 zusammen 0,9 statt 1 oder 100.“); add the missing co-owner or
correct the shares and calculate again. The Wirtschaftsplan applies the same rule to the owners of its
first day: „Berechnen“ and „Finalisieren“ on the plan stop with a „Fehler“ naming the unit, the plan
start and the sum („… ergeben zum Planbeginn am 01.01.2026 zusammen 80 statt 1 oder 100. …“) and say
to correct the shares with „Korrigieren“ in the unit's Eigentümer-Historie; „Finalisieren“ calculates
again from the current history, so shares changed after the last „Berechnen“ are caught there too.
A plan that was finalized earlier stays as it is.

A share or start date typed wrongly is corrected in the unit's „Eigentümer-Historie“: „Korrigieren“
on the row opens „Eintrag korrigieren“ with the start date and the „MEA-Anteil“; saving marks the old
entry „Korrigiert“ (with who corrected it and when) and adds the corrected entry in its place.
The old entry stays visible but no calculation reads it any more; settlements and plans that are
already finalized stay as they are, drafts and later calculations use the corrected values. An
entry that was already corrected cannot be corrected again, correct the new entry instead; a
correction that would overlap another entry of the same person is refused with the reason.

If a finalized Wirtschaftsplan covers the period, a corrected start can make the Hausgeld Soll refuse the
unit („Die Eigentumszeiträume oder Miteigentumsanteile von Einheit 2 passen nicht zum finalisierten
Wirtschaftsplan 2026 …“): the plan froze its owners at its start. Open the plan under „Wirtschaftspläne“,
„Korrektur erstellen“ and finalize the correction plan; it is computed from the corrected history, and the
Hausgeld Soll answers again. A co-owner who joins after the plan start stays refused whatever the plan
says: correct such a start to the plan start. The correction dialog gives the same hint before saving. Thirds stored with six decimals (0,333333) are accepted. The
Hausgeld Soll and special levies divide by the same ratio but do not stop on a wrong sum, so they can
already exist while the annual settlement is refused. Rules and values:
[M4 §4.3.3](../m4-weg-abrechnung.md#433-co-owner-shares-are-ratios-inside-their-unit-404).

## Special levies backend (Sonderumlagen)

`POST /api/special-levies` creates a one-time special levy with `property_id`,
explicit `accounting_scope_id`, positive `amount` accurate to the cent, `due_date`, and
required `resolution_id`. The resolution must belong to the same organization and
property and have the recorded result `ANGENOMMEN`; votes and quorum are not
recalculated. Missing/null references return 422 with
“Eine Sonderumlage braucht einen Beschluss.” and create no obligation or audit row.
Complete WEG property scopes are supported;
incomplete MEA/ownership bases and partial scopes are explicitly rejected.
The distribution uses the owners on the due date, for co-ownership their
positive shares within the unit, and the existing cent-exact remainder distribution.
10,000 EUR on MEA 300/300/400 yields 3,000/3,000/4,000 EUR.
The shares of a levy come out by unit number in natural order (1, 2, 10, G1) in the answers of `POST` and
`PUT`, in `GET /api/special-levies` and on the page Sonderumlagen, so the order is the same after an export
and an import, which give every row a new id. Co-owners of one unit tie on the number and end in the order
of their owner ids.
A levy is allocated to the uncorrected ownership entries of the due date only. The database
refuses a counting allocation on an entry that was already corrected when the levy was created
(revision 0219, `Allocation does not match due-date ownership`) for every insert that leaves the
levy's `created_at` to the database; a direct write that dates the levy before the correction is
not caught. An allocation
that still names the entry it was calculated from, corrected after the levy, stays valid, and an
archive of that state is restored as it was.

Amounts, due dates, scopes and shares remain immutable after creation. Historical
unlinked levies remain usable in accounts and dunning and show “ohne Beschlussbezug”.
`PUT /api/special-levies/{id}/resolution` accepts an adopted same-property resolution
once. Retrying the same reference returns the persisted levy; replacement returns
409 and clearing is refused. The link does not recompute any allocation.
Native organization archives and operator restores retain their historical INSERT
semantics. Import selects each archived levy’s explicit scope for its native
INSERT checks and then restores the prior context; ordinary service/API creation
always requires an adopted reference. Later MEA changes
do not recalculate old levies; a later change of the ownership history does move the unit's amount
(see below). `GET /api/special-levies` reads with an optional
property/scope filter under actual scope and source permissions; incomplete
access is not output as a complete empty list. A levy is read only in its own scope, so once an
organization holds one, a read without an accounting scope is refused with the German 409
of classified data („Wählen Sie einen eindeutigen Abrechnungskreis …“) wherever it could
include a levy: the organization-wide overviews (the Fristen and their context, the Mahnlauf,
the open items of all leases), every account or new notice of one tenant lease or one owner
that touches a property with classified finance, the levy's own property included, and the
annual overview or the bank matching of a property that has classified finance or an accounting
scope of its own.
`GET /api/fristen/context` answers `requires_accounting_scope: true`, so the Mahnlauf offers the
scope selector. The account or a new notice of one tenant lease or one owner whose properties
have no classified finance (no scope-bound inputs, no levy), such as a property without an
accounting scope, is answered as before the levy (#739). A lease belongs to the property of its
unit; an owner is judged by every property of its uncorrected ownership entries, payments, plan
lines and levy allocations. The read of one property is answered the same way when the property
has no classified finance and no accounting scope, so there is nothing to select: the annual
overview of such a property (`GET /api/reports/property-year` and the readers that share it) and
the matching of the bank transactions of its unscoped bank accounts show what they showed before
the levy (#816), and so do its downloads: the two CSV exports of the annual overview
(`GET /api/reports/property-year.csv` and `.../anlage-v.csv`) and the DATEV sources, preview and
file (`GET /api/reports/datev/sources`, `POST /api/reports/datev/preview` and `/datev.csv`) have
the content they had before the levy (#840). So do the SEPA routes of a bank account of such a
property that no accounting scope is bound to (`/api/payments/sepa/...`: the account page, the
creditor, the mandates and their change or revocation, the preview and the collection file): the
property of the account is named, so the direct debits of its tenants can still be prepared (#867).
A property with a scope of its own is still read and exported through that scope, and without it is
refused. The decision is one database function,
`report_scope_source_access(org, sphere, capability, lease, owner, property)` (migrations 0193 and
0199, the sixth argument is optional), which falls back to the three-argument function of 0127;
since revision 0237 the runtime role executes only the six-argument one. Reads, the two kinds of
download and the SEPA routes ask it through `FinancialScopeService.report_sources_open`, the downloads with the capability `export` and the
property they concern, the SEPA routes with the capability `read` and the property of the bank
account. The downloads of the levy's own property and of a property that has classified finance or
a scope of its own are refused without the scope as the reads are, and so are the SEPA routes of an
account bound to no scope on such a property (404 „Die Mietdaten dieses Objekts sind nicht vollständig zugänglich.“); an
account that is bound to a scope is served through that scope, as before. The function still
refuses an unscoped export that names no property, and the same holds for a SEPA call that would
name none, though none exists: every SEPA route names one bank account, and a bank account always
belongs to a property. A caller without access to the levy's scope gets no levy data from any SEPA
route: the page, the preview and the file of an account without a scope hold only that account, its
tenants and their mandates, and the account bound to the levy's scope is not found (404
„Bankkonto nicht gefunden oder nicht zugänglich.“). The levy itself is exported only
through its scope, with export access to it and to its sources, so a caller without that access gets
no levy data: without the export right on the scope the answer is 404 „Abrechnungskreis nicht gefunden
oder nicht zugänglich.“, and with it but without access to the scope's sources 404 „Sie dürfen nicht alle Daten
dieser Auswertung exportieren.“ for the CSV exports and „Sie dürfen nicht alle dafür benötigten Finanzdaten
exportieren.“ for DATEV.
Reads with the levy's scope are unchanged. The Hausgeld account of the
unit counts the levy once as `SONDERZAHLUNG` in the
due month, even without an economic plan; regularly booked special payments
reduce the open amount. Under `/sonderumlagen`, property and read scope are
selected; write roles explicitly select the creation scope as well as amount
and due date plus “Beschluss *”. The levy links to the meeting date and TOP, using
the frozen register date when available. Its register entry shows
“Sonderumlage 1.200,00 €, fällig 01.07.2026” with a link back to the selected scope.
These summaries use the existing financial/source read grants; reading a register
does not itself disclose levy amounts. The page shows the counting shares with owner and
unit names and uses the existing account/dunning pages. Without an
economic plan, a WEG property and its scope can be explicitly selected there.
The annual settlement counts the levy as an additional Soll of the owner: the levies that fall due
within the settlement period (both days inclusive) reduce the Abrechnungsspitze, their booked
`SONDERZAHLUNG` payments appear as “Sonderumlage gezahlt”, and what is still owed or overpaid joins
the “Zahlbetrag” ([M4 §2.4](../m4-weg-abrechnung.md#24-origin-of-expected-advances-booked-hausgeld-and-the-payment-amount),
ADR-0007 amendment of 2026-11-15, confirmed on 2026-12-09). The costs a levy
financed are distributed as usual; no cost is linked to a levy.
The allocation follows the ownership on the due date. Recording a sale after the levy was created
(`PATCH /api/ownership/{id}` for the seller's end and `POST /api/ownership` for the buyer), moving a
start or end across the due date or correcting a co-owner's share moves the unit's amount of that
levy to the owners of the due date, co-owners by their shares, to the cent, in the same transaction
and with the audit entry `special_levy.allocation_moved`. Allocation rows stay immutable: the old rows
get a marker (who and when, table `special_levy_allocation_supersession`) and stop counting, the levy
list, the unit account, dunning, the Fristen monitor and the annual settlement read the counting rows
only. A levy due before the change stays with the seller; payments already booked stay with the owner
who paid; an issued dunning notice of the seller is not rewritten, and the buyer's first notice for the
levy is level 1. When the sale is recorded in two steps nothing moves until the buyer is added (the
annual settlement refuses the ownership gap meanwhile). An
actor without read and prepare access to the levy's accounting scope cannot record a change that
would move that levy (409 `ownership_levy_access`); a change that moves nothing is accepted. The organization export carries the superseded
rows with their markers and an import restores them. A levy that was already allocated to a
seller before this rule is not rewritten by the upgrade; the annual settlement refuses it
(`weg_levy_owner_mismatch`). Every write to the unit's ownership history runs the move, also a `PATCH`
with an unchanged end date, and moves such a levy when the owners or shares of its due date differ.
A draft owner dunning notice written before a move is refused at issue (409 `dunning_levy_moved`) when
the Soll of one of its levy items differs from the unit's current share of that levy across all co-owners.
An older draft without a levy reference compares the total due that day and can issue only
if exactly one levy matches. Several matches with the same total give 409 `dunning_item_missing`. Delete the
draft and create the notice again.
Special levies become overdue only after their actual due date (plus grace period);
payments of the same month settle the earliest due levy first. On one due date the levy
recorded first is settled first. Each levy has its own dunning history.
`features/special_levy.feature` exercises the ordinary API and browser flow at
1280 and 360 px: 1,200 EUR split by 600/400 MEA yields 720/480 EUR, due 1 July 2026,
with the adopted roof-repair resolution from 15 May under TOP 3. The earlier
`scripts/acceptance/t33_special_levies_browser.cjs` predates mandatory resolution
selection; the feature is the current creation-path check.

## Deleting a planned meeting

**Versammlung löschen** on a planned meeting deletes it together with its TOPs and resolutions. The confirmation names
them („1 TOP und 2 Beschlüsse dieser Versammlung werden mit gelöscht“); each is deleted the way it is on its own and
leaves its own audit event, and the meeting's event carries the numbers. A meeting stays, with a German reason from
the API (409), when it has been held (`meeting_held`) or when one of its resolutions is entered into the
Beschluss-Sammlung (`meeting_has_registered_resolution`): a register entry is immutable and keeps naming its
resolution, and nothing of the meeting is deleted then. Since a resolution is entered only once its meeting is held
(below), the second reason meets a planned meeting only where an entry was written before that rule. A meeting of
another organization answers 404, as an unknown one does.

## Invitation to the owners' meeting

„Einladung als PDF“ (invitation as PDF) in the meeting detail opens
`GET /api/meetings/{id}/invitation.pdf` in the browser. Each owner-profile identity
entitled at the meeting date receives its own page with name,
postal address, date/place, existing invitation text, and sorted agenda.
Multiple units of the same profile produce no duplicate letters; co-owners
with separate profiles receive separate pages. Property and contact export permissions
are checked before and after rendering; a blocked contact does not produce a
seemingly complete partial output. Missing addresses, empty recipient lists,
or page overflow are rejected with 422, not invented or truncated.

The meeting page shows the e-mail dispatch panel for every meeting. While the
invitation cannot be produced, the history `GET /api/mail/invitation/{id}` still answers
with the recorded attempts and a `blocker` instead of the 422: `owner_address_missing`
lists the owners (`person_id`, `name`) whose name or postal address is incomplete, and
`no_owner_at_meeting_date` carries the `property_id`; it is `null` when nothing is open.
The panel shows the blocker as a note, not as a load error: „Für die Einladung fehlt die
Postanschrift von: Anna Berg“ with a link to each person, or „Zum Versammlungstermin ist
noch kein Eigentümer eingetragen.“ with a link to the units of the property. It offers
no recipient choice and no send button until the blocker is gone; earlier attempts and
their stored PDFs stay listed. Only owners whose contact the viewer may export are named:
when any owner at the meeting date is outside that, the history is refused with 404 as
before and names nobody. The PDF and the send keep the 422 refusals above; the note on the
page tells a user who clicked „Einladung als PDF“ what is missing.

With fewer than 21 calendar days from the export/read date, the shared
backend notice appears in UI and PDF (§ 24 Abs. 4 WEG). It confirms neither dispatch nor
timely receipt. The export changes no meeting, agenda,
ownership history, or existing minutes. The real Chrome flow is repeatable with
`scripts/acceptance/t34_meeting_invitation_browser.cjs`.

### Dates in the resolution register

A resolution can be entered into the Beschluss-Sammlung only once its meeting is held
(„Als durchgeführt markieren“; the page offers „In Beschluss-Sammlung“ on held meetings only). The API
refuses a resolution of a planned meeting with 409 (`meeting_not_held`, German reason „Der Beschluss kann noch
nicht in die Beschluss-Sammlung übernommen werden: Die Versammlung ist noch nicht durchgeführt. …“) and writes
nothing: the entry is immutable and freezes the meeting's date and place, which a planned meeting can still
change. An unknown resolution or one of another organization still answers 404, and a resolution already
entered 409 as before.

Each meeting resolution entered into the Beschluss-Sammlung stores its meeting date
and place as immutable copies. The page and newly generated PDF extracts show
“Datum der Versammlung” first and “Eingetragen am” second. The latter is the actual
registration day; registering an older meeting does not backdate the entry.
Existing entries receive their meeting date during the reviewed 0167 upgrade,
without changing their entry dates, wording, locations, numbering or references.
Stored PDFs remain unchanged. Written and court resolutions remain unsupported.
