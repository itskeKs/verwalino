import { Notice } from "./ui/notice";
import { formatDate } from "../lib/format";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { errorMessage } from "../api/client";
import { getDunningSettings, saveDunningSettings } from "../api/endpoints";
import type { DunningSettings } from "../api/types";
import { amountInputValue, amountReader } from "../lib/germanAmount";

const FEES = ["fee_level_1", "fee_level_2", "fee_level_3"] as const;
type Fees = Record<(typeof FEES)[number], string>;
// The fees as the inputs show them: what is stored, in German notation (`2,50`).
const feeTexts = (settings: Pick<DunningSettings, (typeof FEES)[number]>): Fees => ({
  fee_level_1: amountInputValue(settings.fee_level_1), fee_level_2: amountInputValue(settings.fee_level_2), fee_level_3: amountInputValue(settings.fee_level_3),
});

// Documented constant (DESIGN.md): show the notice from this many days before
// the stored statutory base-rate table ends until a release extends it.
const BASE_RATE_NOTICE_DAYS = 60;

function daysUntil(date: string): number {
  const [year, month, day] = date.split("-").map(Number);
  const target = Date.UTC(year, month - 1, day);
  const now = new Date();
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((target - today) / 86_400_000);
}

export function DunningSettingsForm({ editable }: { editable: boolean }) {
  const [settings, setSettings] = useState<DunningSettings | null>(null);
  const [fees, setFees] = useState<Fees | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    getDunningSettings().then(value => {
      if (active) { setSettings(value); setFees(feeTexts(value)); }
    }).catch(reason => {
      if (active) setError(errorMessage(reason));
    });
    return () => { active = false; };
  }, [revision]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!editable || !settings || !fees || saving) return;

    setError("");
    setMessage("");
    const body = { default_interest_enabled: settings.default_interest_enabled } as
      Pick<DunningSettings, "fee_level_1" | "fee_level_2" | "fee_level_3" | "default_interest_enabled">;
    const amounts = amountReader();
    FEES.forEach((fee, index) => { body[fee] = amounts.required(`Mahngebühr Stufe ${index + 1} (EUR)`, fees[fee], { nonNegative: true }); });
    if (amounts.refusal) {
      setError(amounts.refusal.message);
      return;
    }

    setSaving(true);
    try {
      const saved = await saveDunningSettings(body);
      setSettings({ ...saved, base_rate_covered_until: settings.base_rate_covered_until });
      setFees(feeTexts(saved));
      setMessage("Mahneinstellungen gespeichert.");
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  return (
    <details className="card [&::details-content]:grid [&::details-content]:gap-4">
      <summary className="cursor-pointer font-semibold">Mahneinstellungen</summary>
      {!settings && !error && <p role="status">Mahneinstellungen werden geladen…</p>}
      {settings && fees && (
        <form onSubmit={save} className="grid gap-4 [&>*]:!my-0">
          {settings.base_rate_covered_until !== null
            && daysUntil(settings.base_rate_covered_until) <= BASE_RATE_NOTICE_DAYS && (
            <p className="muted">
              Der amtliche Basiszinssatz ist nur bis {formatDate(settings.base_rate_covered_until)}{" "}
              hinterlegt. Mahnungen mit Verzugszinsen sind danach erst mit dem nächsten Update möglich.
            </p>
          )}
          <fieldset disabled={saving} className="form-grid min-w-0 border-0 p-0 [&>*]:!my-0">
            {FEES.map((fee, index) => (
              <label key={fee}>
                Mahngebühr Stufe {index + 1} (EUR)
                <input inputMode="decimal" required readOnly={!editable}
                  value={fees[fee]}
                  onChange={event => {
                    setMessage("");
                    setFees({ ...fees, [fee]: event.target.value });
                  }} />
              </label>
            ))}
            <label className="form-full-width">
              <input type="checkbox" checked={settings.default_interest_enabled}
                disabled={!editable}
                onChange={event => {
                  setMessage("");
                  setSettings({ ...settings, default_interest_enabled: event.target.checked });
                }} />
              Verzugszinsen automatisch berechnen
            </label>
          </fieldset>
          <p className="muted">Die Mahngebühren gelten nur für Mieter. Mahnungen an Eigentümer berechnen die Gebühr, die die Eigentümer der WEG beschlossen haben und die am Objekt hinterlegt ist, sonst keine Gebühr. Die Einstellungen gelten für neue Einzelmahnungen und Mahnläufe. Die Voreinstellung für Stufe 1 beträgt {"0,00\u00a0€"}.</p>
          {editable && <div className="actions"><button className="btn btn--primary" disabled={saving}>Mahneinstellungen speichern</button></div>}
        </form>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {!settings && error && <div className="actions"><button className="btn" onClick={() => {
        setError("");
        setRevision(value => value + 1);
      }}>Erneut laden</button></div>}
      {message && <Notice tone="success" confirmation onClose={() => setMessage("")}>{message}</Notice>}
    </details>
  );
}
