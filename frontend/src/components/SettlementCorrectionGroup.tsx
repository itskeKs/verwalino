import { DataTable } from "./ui/table";
import { BreakableText } from "./ui/BreakableText";
import { Notice } from "./ui/notice";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import { finalizeSettlementCorrectionGroup, listSettlements, previewSettlementCorrectionGroup } from "../api/endpoints";
import type { CorrectionGroupPreview, CorrectionGroupRequest, CostEntry, ExternalAmountIn, LeaseRecord, ManualAmountIn, SettlementRun } from "../api/types";
import { centsFromDecimal, countOf, formatDate, formatMoney } from "../lib/format";
import { amountInputValue, amountReader } from "../lib/germanAmount";
import { settlementDirected } from "../lib/settlementContext";
import { needsExternalInput, needsManualInput } from "../lib/settlementInputNeeds";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "./ui/dialog";

type Props = {
  run: SettlementRun;
  label: (item: SettlementRun) => string;
  costs: CostEntry[];
  leases?: Pick<LeaseRecord, "id" | "valid_from" | "valid_to">[];
  costLabel: (id: string) => string;
  manual: ManualAmountIn[];
  external: ExternalAmountIn[];
  notice: string;
  disabled?: boolean;
  onSuccess: (runs: SettlementRun[]) => void;
};

type Row = {
  draft: SettlementRun;
  original: SettlementRun;
  fields: { id: string; label: string; manual: boolean; value: string; period?: Pick<ExternalAmountIn, "period_from" | "period_to"> }[];
};

function makeRow(props: Props, draft: SettlementRun, original: SettlementRun): Row {
  const current = draft.id === props.run.id;
  const manual = current ? props.manual : draft.extra_inputs?.manual_amounts;
  const external = current ? props.external : draft.extra_inputs?.external_amounts;
  const lease = props.leases?.find(item => item.id === draft.lease_agreement_id);
  const fields = props.costs.filter(cost =>
    (cost.counted_entry_id === undefined ? !cost.superseded_by_id : cost.counted_entry_id === cost.id) &&
    cost.tenant_apportionable !== "NICHT_UMLAGEFAEHIG" &&
    cost.service_period_from <= draft.period_end && cost.service_period_to >= draft.period_start &&
    (needsManualInput(cost) || needsExternalInput(cost)) &&
    !draft.extra_inputs?.heating_inputs?.some(input => input.cost_entry_id === cost.id)
  ).flatMap((cost): Row["fields"] => {
    const matches = (item: ManualAmountIn | ExternalAmountIn) => item.cost_entry_id === cost.id && item.unit_id === draft.unit_id;
    const name = props.costLabel(cost.id);
    if (needsManualInput(cost)) {
      const raw = manual?.find(matches)?.amount;
      return [{ id: cost.id, manual: true, label: `Manueller Betrag · ${name}`,
        value: current ? raw ?? "" : amountInputValue(raw) }];
    }
    // A provider charge belongs to one occupancy slice. Keep saved windows and
    // use the lease's inclusive dates for new amounts after a tenant change.
    const saved = draft.extra_inputs?.external_amounts?.filter(matches) ?? [];
    const edited = external?.find(matches);
    return (saved.length ? saved : [edited]).map((entry, index) => {
      const from = entry?.period_from ?? (lease && [lease.valid_from, draft.period_start, cost.service_period_from].sort().at(-1));
      const to = entry?.period_to ?? (lease && [lease.valid_to ?? draft.period_end, draft.period_end, cost.service_period_to].sort()[0]);
      const period = from && to && from <= to ? { period_from: from, period_to: to } : undefined;
      const window = period ? ` · ${formatDate(period.period_from)} bis ${formatDate(period.period_to)}` : "";
      return { id: cost.id, manual: false, period, label: `Externe Abrechnung · ${name}${window}`,
        value: current && index === 0 && edited ? edited.tenant_amount : amountInputValue(entry?.tenant_amount) };
    });
  });
  return { draft, original, fields };
}

function connectedCorrections(run: SettlementRun, runs: SettlementRun[], originals: Map<string | null, SettlementRun>, costs: CostEntry[]) {
  // The list exposes mandate and saved input evidence. The server validates
  // the actual accounting scope and confirmed cost-chain membership.
  const counted = new Map(costs.map(cost => [cost.id, cost.counted_entry_id ?? cost.id]));
  function chains(item: SettlementRun) {
    return new Set([item, originals.get(item.id)].flatMap(member => [
      ...(member?.extra_inputs?.manual_amounts ?? []),
      ...(member?.extra_inputs?.external_amounts ?? []),
    ]).map(amount => counted.get(amount.cost_entry_id) ?? amount.cost_entry_id));
  }
  const eligible = runs.filter(item => item.id !== run.id && item.run_type === "BK_MIETER" &&
    item.status === "draft" && originals.has(item.id) && item.management_mandate_id === run.management_mandate_id);
  const links = chains(run);
  const remaining = eligible.map(item => ({ item, chains: chains(item) }));
  const connected: SettlementRun[] = [];
  while (connected.length < 10) {
    const index = remaining.findIndex(candidate => [...candidate.chains].some(chain => links.has(chain)));
    if (index < 0) break;
    const [candidate] = remaining.splice(index, 1);
    connected.push(candidate.item);
    candidate.chains.forEach(chain => links.add(chain));
  }
  const sameFlatAmounts = (item?: SettlementRun) => (item?.extra_inputs?.manual_amounts ?? [])
    .filter(amount => amount.unit_id === run.unit_id)
    .map(amount => counted.get(amount.cost_entry_id) ?? amount.cost_entry_id);
  const shared = new Set([...sameFlatAmounts(run), ...sameFlatAmounts(originals.get(run.id))]);
  const standing = runs.filter(item => item.status === "finalized" && !item.superseded_by_id &&
    item.run_type === "BK_MIETER" && item.unit_id === run.unit_id &&
    item.lease_agreement_id !== run.lease_agreement_id && item.management_mandate_id === run.management_mandate_id && sameFlatAmounts(item).some(id => shared.has(id)));
  return { candidates: connected, standing };
}

function totals(item: { total_cost: string | null; balance: string | null }) {
  return `${item.total_cost === null ? "—" : formatMoney(centsFromDecimal(item.total_cost))} / ${settlementDirected(item.balance)}`;
}

function groupRefusalMessage(error: unknown): string {
  const refusal = error instanceof ApiError ? `${error.status}:${error.code}` : "";
  switch (refusal) {
    case "422:correction_group_direct_amount_required":
      return "Für diesen Mietzeitraum fehlt ein Betrag. Bitte geben Sie einen Betrag ein, auch wenn dieser 0,00 € beträgt.";
    case "422:correction_group_not_correction":
      return "Nur Korrekturabrechnungen im Entwurf können gemeinsam finalisiert werden.";
    case "422:correction_group_mixed":
      return "Gemeinsam finalisiert werden können nur Korrekturabrechnungen desselben Objekts und desselben Abrechnungskreises.";
    case "422:correction_group_unlinked":
      return "Diese Korrektur hat keine gemeinsame Kostenposition mit den anderen Korrekturen. Bitte finalisieren Sie sie einzeln.";
    case "422:direct_amounts_exceed_cost":
      return "Die eingegebenen Beträge überschreiten den umlagefähigen Betrag einer Kostenposition. Bitte prüfen Sie die Beträge der Korrektur.";
    case "422:direct_amounts_across_statements_exceed_cost":
      return "Die Beträge über alle Abrechnungen überschreiten den umlagefähigen Betrag einer Kostenposition. Bitte prüfen Sie die Beträge der Korrekturen.";
    case "422:manual_amount_differs_across_statements":
      return "Der manuelle Betrag derselben Einheit weicht zwischen Abrechnungen ab. Bitte gleichen Sie die Beträge an.";
    case "422:apportionable_amount_exceeds_cost":
      return "Der umlagefähige Betrag überschreitet die Gesamtkosten einer Kostenposition. Bitte prüfen Sie die Kostenposition.";
    case "422:financial_inputs_incomplete":
      return "Die Datengrundlage ist unvollständig oder wurde geändert. Bitte prüfen und bestätigen Sie die Datengrundlage der Korrekturen erneut.";
    case "409:correction_group_stale":
      return "Die Vorschau ist nicht mehr aktuell. Bitte prüfen Sie die Korrekturen erneut.";
    case "409:settlement_period_conflict":
      return "Der Abrechnungszeitraum überschneidet eine finalisierte Abrechnung dieses Mietvertrags. Bitte prüfen Sie den Zeitraum.";
    case "409:SCOPE_INPUTS_UNCLASSIFIED":
      return "Finanzdaten haben noch keinen Abrechnungskreis. Bitte prüfen Sie den Bestand unter „Berechtigungen“.";
    case "409:SCOPE_ACCOUNT_UNCLASSIFIED":
      return "Bankkonten haben noch keinen Abrechnungskreis. Bitte prüfen Sie die Zuordnung unter „Bankkonten“.";
    default:
      return "Die gemeinsame Prüfung ist nicht möglich. Bitte prüfen Sie die Angaben der einzelnen Korrekturen.";
  }
}

export function CorrectionGroupSuccess({ runs, label }: Pick<Props, "label"> & { runs: SettlementRun[] }) {
  const [closed, setClosed] = useState(false);
  if (closed) return null;
  return <Notice tone="success" confirmation onClose={() => setClosed(true)}><section className="grid gap-2 [&>*]:!my-0">
    <strong>{countOf(runs.length, "Korrektur finalisiert.", "Korrekturen finalisiert.")}</strong>
    {runs.map(item => <p key={item.id}><BreakableText>{label(item)}</BreakableText>{" "}
      <Link className="link underline" to={`/abrechnungen/${item.id}`}>Abrechnung öffnen</Link></p>)}
  </section></Notice>;
}

export function SettlementCorrectionGroup(props: Props) {
  const { run, label } = props;
  const [runs, setRuns] = useState<SettlementRun[]>([]);
  const [failed, setFailed] = useState(false);
  const [rows, setRows] = useState<Row[]>([]);
  const [preview, setPreview] = useState<CorrectionGroupPreview>();
  const [error, setError] = useState<{ message: string; id?: string; costId?: string; missing?: string }>();
  const [busy, setBusy] = useState<"preview" | "finalize">();
  const dialog = useRef<HTMLDivElement>(null);
  const [removed, setRemoved] = useState<Row[]>([]);

  useEffect(() => {
    let active = true;
    listSettlements(run.property_id).then(items => {
      if (active) setRuns(items);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [run.property_id]);

  const originals = new Map(runs.filter(item => item.status === "finalized" && item.superseded_by_id)
    .map(item => [item.superseded_by_id, item]));
  const { candidates, standing } = connectedCorrections(run, runs, originals, props.costs);
  if (failed) return run.delete_restriction?.code === "SETTLEMENT_DELETE_CORRECTION"
    ? <Notice tone="error">Weitere Korrekturen konnten nicht geladen werden.</Notice> : null;
  if (!originals.has(run.id)) return null;
  if (!candidates.length) return <>{standing.map(item => <p key={item.id} className="settlement-correction-hint muted">
    Wenn Sie den gemeinsamen manuellen Betrag ändern, erstellen Sie auch eine Korrektur für{" "}
    <Link className="link underline" to={`/abrechnungen/${item.id}`}><BreakableText>{label(item)}</BreakableText></Link>.
  </p>)}</>;

  function edit(next: Row[]) {
    setRows(next);
    setPreview(undefined);
    setError(error?.missing && next.some(row => row.fields.some(field => !field.value.trim()))
      ? { message: "", missing: error.missing } : undefined);
  }

  function refuse(message: string, id?: string, costId?: string, missing?: string) {
    setPreview(undefined);
    setError({ message, id, costId, missing });
    requestAnimationFrame(() => dialog.current?.querySelector<HTMLElement>("[role=alert]")?.focus());
  }

  async function submit(finalize: boolean) {
    const members: CorrectionGroupRequest["members"] = [];
    for (const { draft, fields } of rows) {
      const reader = amountReader();
      const manual_amounts: ManualAmountIn[] = [];
      const external_amounts: ExternalAmountIn[] = [];
      for (const field of fields) {
        const amount = reader.optional(field.label, field.value, null);
        if (reader.refusal) return refuse(`${label(draft)}: ${reader.refusal.message}`, draft.id, field.id);
        if (amount === null) continue;
        const key = { cost_entry_id: field.id, unit_id: draft.unit_id! };
        if (field.manual) manual_amounts.push({ ...key, amount });
        else external_amounts.push({ ...field.period, ...key, tenant_amount: amount });
      }
      members.push({ run_id: draft.id, manual_amounts, external_amounts });
    }
    setError(undefined);
    setBusy(finalize ? "finalize" : "preview");
    try {
      if (finalize && preview) {
        const result = await finalizeSettlementCorrectionGroup({ members, preview_digest: preview.preview_digest });
        props.onSuccess(rows.filter(row => result.members.some(item => item.run_id === row.draft.id)).map(row => row.draft));
      } else {
        setPreview(await previewSettlementCorrectionGroup({ members }));
      }
    } catch (err) {
      const detail = err instanceof ApiError ? err.payload as { settlement_run_id?: string; cost_entry_id?: string } : undefined;
      const message = groupRefusalMessage(err);
      if (err instanceof ApiError && err.status === 422 && err.code === "correction_group_direct_amount_required") {
        const member = rows.find(row => row.draft.id === detail?.settlement_run_id);
        const field = member?.fields.find(item => item.id === detail?.cost_entry_id);
        const blank = member?.fields.some(item => item.id === detail?.cost_entry_id && !item.value.trim());
        if (blank) return refuse("", undefined, undefined, message);
        if (member) return refuse(`${label(member.draft)}${field ? ` · ${field.label}` : ""}: ${message}`,
          member.draft.id, field?.id, message);
        if (rows.some(row => row.fields.some(item => !item.value.trim()))) return refuse("", undefined, undefined, message);
      }
      refuse(message, detail?.settlement_run_id, detail?.cost_entry_id);
    } finally {
      setBusy(undefined);
    }
  }

  const title = "Korrekturen gemeinsam finalisieren";
  return <>
    <button className="btn" disabled={props.disabled} onClick={() => edit([run, ...candidates.slice(0, 9)].map(item => makeRow(props, item, originals.get(item.id)!)))}>{title}</button>
    <Dialog open={rows.length > 0} onOpenChange={open => { if (!open && !busy) { edit([]); setRemoved([]); } }}>
      <DialogContent ref={dialog} className="today settlement-journey correction-group">
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription>Die Korrekturen werden zusammen geprüft und nur gemeinsam finalisiert. Die bisherigen Abrechnungen bleiben unverändert gespeichert. Für alle anderen Angaben gilt die zuletzt gespeicherte Berechnung der jeweiligen Korrektur.</DialogDescription>
        <p>{props.notice}</p>
        {candidates.length > 9 && <p>Es können höchstens zehn Korrekturen gemeinsam geprüft werden. Weitere verbundene Entwürfe wurden nicht ausgewählt.</p>}
        {error?.message && <p role="alert" tabIndex={-1} className="error-text"><BreakableText>{error.message}</BreakableText></p>}
        {rows.map(row => <fieldset key={row.draft.id} disabled={!!busy}>
          <legend><BreakableText>{label(row.draft)}</BreakableText></legend>
          {row.fields.map((field, index) => {
            const blank = error?.missing && !field.value.trim();
            const errorId = `amount-error-${row.draft.id}-${index}`;
            return <div key={field.id + index}>
              <label>{field.label}
                <input inputMode="decimal" placeholder="0,00" value={field.value}
                  aria-describedby={blank ? errorId : undefined}
                  aria-invalid={blank || (error?.id === row.draft.id && error.costId === field.id)}
                  onChange={event => edit(rows.map(item => item !== row ? item : {
                    ...row, fields: row.fields.map(f => f === field ? { ...f, value: event.target.value } : f),
                  }))} />
              </label>
              {blank && <p className="error-text" id={errorId} role="alert" tabIndex={-1}>{error.missing}</p>}
            </div>;
          })}
          {row.draft.id !== run.id && <div className="actions">
            <button className="btn" onClick={() => {
              setRemoved([...removed, row]);
              edit(rows.filter(item => item !== row));
            }}>Entfernen</button>
          </div>}
        </fieldset>)}
        {removed.map(row => <div key={row.draft.id} className="correction-removed">
          <span><BreakableText>{label(row.draft)}</BreakableText> entfernt.</span>
          <button className="btn" disabled={!!busy} onClick={() => {
            setRemoved(removed.filter(item => item !== row));
            edit([...rows, row]);
          }}>Rückgängig</button>
        </div>)}
        {preview && <DataTable wide>
          <thead><tr><th>Abrechnung</th><th>Bisher: Kosten / Saldo</th><th>Neu: Kosten / Saldo</th></tr></thead>
          <tbody>{rows.map(({ draft, original }) => <tr key={draft.id}>
            <td data-label="Abrechnung"><BreakableText>{label(draft)}</BreakableText></td>
            <td data-label="Bisher: Kosten / Saldo">{totals(original)}</td>
            <td data-label="Neu: Kosten / Saldo">{totals(preview.members.find(item => item.run_id === draft.id)!)}</td>
          </tr>)}</tbody>
        </DataTable>}
        <DialogFooter>
          <button className="btn btn--primary" disabled={!!busy || !preview} onClick={() => submit(true)}>
            {busy === "finalize" ? "Wird finalisiert…" : "Gemeinsam finalisieren"}
          </button>
          <button className="btn" disabled={!!busy || rows.length < 2} onClick={() => submit(false)}>
            {busy === "preview" ? "Prüfung läuft…" : "Gemeinsam prüfen"}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </>;
}
