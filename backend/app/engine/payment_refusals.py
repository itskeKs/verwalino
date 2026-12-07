"""The structured refusals of the payment placement (#1118): what the 422 of a statement that cannot be placed says.

The placement (`app.engine.payment_placement`) raises `RecordRefusal` naming the older statement the user has to correct
first; this module turns it into the `detail` of the answer: `code`, `message` (German, as the software speaks) and the
period of the named statement (`previous_period_start`, `previous_period_end`), and for R6 the frozen figure and the owner.
R6 and R7 keep the messages they have had since the transition of #907. R1 names a correction draft of the older
statement where it has one (`correction_draft_id`), and then says that it can be finalized or deleted instead of created; its
reasons are a late Sonderzahlung of a year without levy block, parts of a share that its reserve bookings split otherwise than
its payment overview, a late booking of several payments in one amount, and (R4) a pair whose other half is still open.
"""

from __future__ import annotations

from app.engine.payment_placement import LEVY_WITHOUT_BLOCK, PARTS, PENDING, R1, R6, R7, ROW, RecordRefusal

# What makes a statement of an older engine unusable as a ground for this one (R1; R4 is `PENDING`), as the message says it.
REASONS = {
    LEVY_WITHOUT_BLOCK: "sie eine nachträglich gebuchte Sonderzahlung ohne Sonderumlage ausweist",
    PARTS: "ihre Rücklagenbuchungen eine Zahlung anders aufteilen als ihre Zahlungsübersicht",
    ROW: "sie eine nachträgliche Buchung mehrerer Zahlungen in einem Betrag über die Rücklage verrechnet hat",
    PENDING: "ihr Teil einer stornierten Zahlung noch offen ist",
}


def refusal_detail(refusal: RecordRefusal, draft_id=None) -> dict:
    statement = refusal.statement
    period = f"{statement.period_start:%d.%m.%Y} bis {statement.period_end:%d.%m.%Y}"
    detail = {
        "code": refusal.code,
        "previous_period_start": statement.period_start.isoformat(),
        "previous_period_end": statement.period_end.isoformat(),
    }
    if refusal.code == R6:
        what = "das gezahlte Hausgeld" if refusal.field == "paid_advances" else "die gezahlten Sonderzahlungen"
        detail.update({
            "field": refusal.field, "owner_profile_id": str(refusal.owner_id),
            "message": (f"Die Abrechnung {period} lässt sich aus den gebuchten Zahlungen nicht nachvollziehen: {what} "
                        "eines Eigentümers weicht von dem ab, was die Zahlungen zum Zeitpunkt ihrer Fertigstellung ergeben. "
                        "Welche Zahlungen sie bereits berücksichtigt hat, lässt sich deshalb nicht bestimmen. Bitte "
                        "korrigieren Sie diese Abrechnung und berechnen Sie die Abrechnung dieses Zeitraums danach erneut.")})
    elif refusal.code == R7:
        detail["message"] = (
            f"Die Abrechnung {period} wurde mit einer älteren Version erstellt, deren Zahlungsstand sich nicht aus den "
            "gebuchten Zahlungen herleiten lässt. Bitte korrigieren Sie diese Abrechnung und berechnen Sie die Abrechnung "
            "dieses Zeitraums danach erneut.")
    else:
        assert refusal.code == R1
        grund = REASONS[refusal.reason]
        head = (f"Die Abrechnung {period} wurde mit einer älteren Programmversion finalisiert. Diese Abrechnung lässt sich "
                f"darauf nicht sicher aufbauen, weil {grund}.")
        if draft_id is None:
            detail["message"] = (f"{head} Bitte legen Sie für die Abrechnung {period} einen Korrekturentwurf an, "
                                 "finalisieren Sie ihn und berechnen Sie diese Abrechnung danach erneut.")
        else:
            detail["correction_draft_id"] = str(draft_id)
            detail["message"] = (f"{head} Für die Abrechnung {period} gibt es bereits einen Korrekturentwurf. Bitte "
                                 "finalisieren Sie diesen Korrekturentwurf oder löschen Sie ihn und legen Sie einen "
                                 "neuen an; berechnen Sie diese Abrechnung danach erneut.")
    return detail
