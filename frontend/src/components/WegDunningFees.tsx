import { Notice } from "./ui/notice";
import { DateField } from "./ui/date-field";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { errorMessage } from "../api/client";
import { getWegDunningFees, saveWegDunningFees } from "../api/endpoints";
import type { WegDunningFee } from "../api/types";
import { amountInputValue, amountMessage, parseGermanAmount } from "../lib/germanAmount";

const LEVELS = [
  { level: 1, name: "Zahlungserinnerung" },
  { level: 2, name: "Mahnung" },
  { level: 3, name: "Letzte Mahnung" },
] as const;

type Row = { amount: string; resolvedOn: string };
type Rows = Record<number, Row>;

function rowsOf(held: WegDunningFee[]): Rows {
  const rows: Rows = {};
  for (const { level } of LEVELS) {
    const fee = held.find(item => item.level === level);
    rows[level] = fee ? { amount: amountInputValue(fee.amount), resolvedOn: fee.resolved_on } : { amount: "", resolvedOn: "" };
  }
  return rows;
}

/**
 * The reminder fee per dunning level that the owners of a WEG property resolved, with the date of the resolution (#1054).
 * A level without a row charges its owners nothing; a row of 0,00 is a resolved fee of nothing and names its date.
 */
export function WegDunningFees({ propertyId, canEdit }: { propertyId: string; canEdit: boolean }) {
  const [held, setHeld] = useState<WegDunningFee[] | null>(null);
  const [rows, setRows] = useState<Rows>({});
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    getWegDunningFees(propertyId).then(value => {
      if (!active) return;
      setHeld(value);
      setRows(rowsOf(value));
    }).catch(reason => {
      if (active) setError(errorMessage(reason));
    });
    return () => { active = false; };
  }, [propertyId, revision]);

  function change(level: number, patch: Partial<Row>) {
    setMessage("");
    setError("");
    setRows(current => ({ ...current, [level]: { ...current[level], ...patch } }));
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!canEdit || !held || saving) return;
    setError("");
    setMessage("");
    const fees: WegDunningFee[] = [];
    for (const { level } of LEVELS) {
      const { amount, resolvedOn } = rows[level];
      const before = held.find(item => item.level === level);
      if (!amount.trim() && !resolvedOn) {
        if (before) {
          setError(`Stufe ${level}: Eine hinterlegte Gebühr lässt sich ändern, zum Beispiel auf 0,00 €, aber nicht leeren.`);
          return;
        }
        continue;
      }
      const parsed = parseGermanAmount(amount);
      if (parsed === null || parsed.startsWith("-")) {
        setError(amountMessage(`Gebühr Stufe ${level}`, true));
        return;
      }
      if (!resolvedOn) {
        setError(`Stufe ${level}: Bitte das Datum des Eigentümerbeschlusses angeben.`);
        return;
      }
      fees.push({ level, amount: parsed, resolved_on: resolvedOn });
    }
    if (fees.length === 0) {
      setError("Bitte für mindestens eine Mahnstufe Betrag und Beschlussdatum angeben.");
      return;
    }
    setSaving(true);
    try {
      const saved = await saveWegDunningFees(propertyId, fees);
      setHeld(saved);
      setRows(rowsOf(saved));
      setMessage("Mahngebühren gespeichert.");
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card grid gap-4 [&>*]:!my-0" aria-labelledby="weg-dunning-fees-heading">
      <h2 id="weg-dunning-fees-heading">Mahngebühren für Eigentümer</h2>
      <p className="muted">
        Die Gebühr je Mahnstufe, die die Eigentümer dieser WEG beschlossen haben, mit dem Datum des Beschlusses.
        Ohne hinterlegte Gebühr berechnet eine Mahnung an Eigentümer dieses Objekts keine Mahngebühr (0,00&nbsp;€).
        Die Mahngebühren der Mahneinstellungen gelten nur für Mieter.
      </p>
      {!held && !error && <p role="status">Mahngebühren werden geladen…</p>}
      {held && (
        <form onSubmit={save} className="grid gap-4 [&>*]:!my-0">
          <fieldset disabled={saving} className="form-grid min-w-0 border-0 p-0">
            {LEVELS.map(({ level, name }) => (
              <div key={level} className="form-full-width grid grid-cols-1 gap-2 min-[480px]:grid-cols-2">
                <div className="grid gap-2">
                <label>
                  Gebühr Stufe {level} – {name} (EUR)
                  <input inputMode="decimal" readOnly={!canEdit}
                    value={rows[level]?.amount ?? ""} onChange={event => change(level, { amount: event.target.value })} />
                </label>
                {!rows[level]?.amount && <span className="muted">Nicht beschlossen</span>}
                </div>
                <label>
                  Beschluss vom (Stufe {level})
                  <DateField readOnly={!canEdit} value={rows[level]?.resolvedOn ?? ""}
                    onChange={event => change(level, { resolvedOn: event.target.value })} />
                </label>
              </div>
            ))}
          </fieldset>
          {canEdit && <div className="actions"><button className="btn btn--primary" disabled={saving}>Mahngebühren speichern</button></div>}
        </form>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {!held && error && <div className="actions"><button className="btn" onClick={() => { setError(""); setRevision(value => value + 1); }}>Erneut laden</button></div>}
      {message && <Notice tone="success" confirmation onClose={() => setMessage("")}>{message}</Notice>}
    </section>
  );
}
