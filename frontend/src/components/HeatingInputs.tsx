import { DataTable } from "./ui/table";
import { BreakableText } from "./ui/BreakableText";
import { Notice } from "./ui/notice";
import { ListState } from "./ui/list-state";
import { meterTypeLabel } from "../lib/domainLabels";
import { useId, useRef, useState } from "react";
import { placePopup, positionWithRetry, useAnchoredPopup } from "./ui/popup";
import { Select } from "./ui/select";
import type { HeatingBaseKey, HeatingConfig, HeatingConsumptionCandidate } from "../api/types";
import { fractionValid, quantityValid, seventy, sliceKey, useHeatingCandidates } from "../lib/heatingInputs";
import { quantityInputValue, quantityMessage } from "../lib/germanAmount";
import { formatDate } from "../lib/format";

export interface HeatingCostOption { id: string; label: string; kind: HeatingConfig["kind"] }

export function HeatingInputs({ options, configs, onChange, candidates, disabled }: {
  options: HeatingCostOption[]; configs: HeatingConfig[]; onChange: (configs: HeatingConfig[]) => void;
  candidates: ReturnType<typeof useHeatingCandidates>; disabled: boolean;
}) {
  function update(config: HeatingConfig, patch: Partial<HeatingConfig>) {
    onChange(configs.map(current => current.cost_entry_id === config.cost_entry_id ? { ...config, ...patch } : current));
  }
  function editSlice(config: HeatingConfig, row: HeatingConsumptionCandidate, field: "consumption" | "base_quantity", value: string) {
    const identity = { unit_id: row.unit_id, period_from: row.period_from, period_to: row.period_to };
    const previous = config.slices.find(slice => sliceKey(slice) === sliceKey(row));
    const next = { ...identity, ...previous };
    if (value.trim()) next[field] = value; else delete next[field];
    update(config, { slices: [...config.slices.filter(slice => sliceKey(slice) !== sliceKey(row)), next]
      .filter(slice => slice.consumption !== undefined || slice.base_quantity !== undefined) });
  }
  return <section className="card" aria-label="Interne Heizkostenverordnung">
    <h2>Interne HeizkostenV</h2>
    <p>Je Kostenposition entweder interne Verteilung oder externer Messdienst. Interne Heizwerte sind unabhängig von Verbrauch / Personenzahl.</p>
    {options.map(option => {
      const config = configs.find(current => current.cost_entry_id === option.id);
      const source = config ? candidates.sourceFor(config) : undefined;
      return <fieldset className="grid gap-4" key={option.id} disabled={disabled}>
        <legend>{option.label}</legend>
        <label className="choice-hang"><input type="checkbox" checked={Boolean(config)} onChange={event => onChange(event.target.checked
          ? [...configs, { cost_entry_id: option.id, kind: option.kind, consumption_fraction: "", base_key: "AREA", consumption_recorded: true,
            mandatory_seventy_percent: false, meter_type: "", slices: [] }]
          : configs.filter(current => current.cost_entry_id !== option.id))} /><span>Intern nach HeizkostenV abrechnen: <BreakableText>{option.label}</BreakableText></span></label>
        {config && <>
          <p>{config.kind === "HEATING" ? "Heizung" : "Warmwasser"} · Externe Messdienstbeträge für diese Position werden nicht gesendet.</p>
          <div className="select-caption-grid form-grid">
            <label>Verbrauchsanteil (0,50–0,70)<input type="text" inputMode="decimal" value={config.consumption_fraction}
              aria-invalid={!fractionValid(config.consumption_fraction)} onChange={event => update(config, { consumption_fraction: event.target.value })} /></label>
            <label>Grundkostenschlüssel<Select value={config.base_key} onChange={event => update(config, { base_key: event.target.value as HeatingBaseKey, slices: [] })}>
              <option value="AREA">Wohnfläche (gespeicherte Einheitsbasis)</option><option value="HEATED_AREA">Beheizte Fläche (gespeicherte Einheitsbasis)</option>
              <option value="VOLUME">Volumen (manuell je Zeitraum)</option>
            </Select></label>
            <MeterType value={config.meter_type} onChange={meter_type => update(config, { meter_type, slices: [] })} />
            <label className="choice-hang"><input type="checkbox" checked={config.consumption_recorded} onChange={event => update(config, {
              consumption_recorded: event.target.checked, slices: config.slices.map(slice => { const next = { ...slice }; delete next.consumption; return next; }),
            })} /><span>Verbrauch erfasst</span></label>
            {config.kind === "HEATING" && <label className="choice-hang"><input type="checkbox" checked={config.mandatory_seventy_percent}
              onChange={event => update(config, { mandatory_seventy_percent: event.target.checked })} /><span>§ 7 Sonderfall: zwingend 70 % Verbrauchsanteil</span></label>}
          </div>
          <p>Verbrauchsanteil und §-7-Sonderfall bewusst wählen; es werden keine Gebäudeeigenschaften angenommen. Zählertyp ausdrücklich auswählen oder eingeben.</p>
          {!fractionValid(config.consumption_fraction) && <p>Verbrauchsanteil zwischen 0,50 und 0,70 eingeben.</p>}
          {config.mandatory_seventy_percent && !seventy(config.consumption_fraction) && <p>Der gewählte §-7-Sonderfall erfordert genau 0,70.</p>}
          {!config.consumption_recorded && <Notice tone="info">Ohne Verbrauchserfassung: 15 % Kürzung des Mieteranteils. Keine manuellen Verbrauchswerte in diesem Modus.</Notice>}
          {!config.meter_type.trim() && <p>Bitte Zählertyp wählen, um die Zeiträume zu laden.</p>}
          {config.meter_type.trim() && <ListState loading={!source || source.loading} error={source?.error ?? null}
            retry={candidates.retry} empty={source?.rows.length === 0 ? "Keine Heizzeiträume verfügbar." : null}
            action={<button type="button" className="btn" onClick={candidates.retry}>Heizbasis erneut laden</button>} />}
          {source && !source.loading && !source.error && source.rows.length > 0 && <>
            <p>Zeiträume umfassen Mieterwechsel und Leerstand. Automatische Zählerwerte werden beim Berechnen frisch geprüft; nur Handänderungen werden gesendet.
              Leeres Feld verwirft eine Handänderung. {config.base_key === "VOLUME" ? "Volumen muss für jeden Zeitraum manuell eingetragen werden." : "Grundmengen stammen aus der gespeicherten Einheitsbasis; Handänderungen überschreiben diese ausdrücklich."}</p>
            <DataTable wide><thead><tr><th>Einheit / Zeitraum</th><th>Grundmenge</th>{config.consumption_recorded && <th>Verbrauch</th>}<th>Quelle / Hinweis</th></tr></thead>
              <tbody>{source.rows.map(row => {
                const override = config.slices.find(slice => sliceKey(slice) === sliceKey(row));
                const label = `${row.unit_label} ${formatDate(row.period_from)}–${formatDate(row.period_to)}`;
                const baseLabel = `Grundmenge ${label}`, useLabel = `Heizverbrauch ${label}`;
                const base = override?.base_quantity ?? (config.base_key === "VOLUME" ? "" : quantityInputValue(row.base_quantity));
                const use = override?.consumption ?? quantityInputValue(row.consumption);
                const baseInvalid = override?.base_quantity !== undefined && !quantityValid(override.base_quantity);
                const useInvalid = override?.consumption !== undefined && !quantityValid(override.consumption);
                return <tr key={sliceKey(row)}><td data-label="Einheit / Zeitraum"><BreakableText>{label}</BreakableText></td><td data-label="Grundmenge"><div className="grid gap-2">
                  <input aria-label={baseLabel} type="text" inputMode="decimal" value={base} aria-invalid={baseInvalid}
                    onChange={event => editSlice(config, row, "base_quantity", event.target.value)} />
                  <small>{override?.base_quantity !== undefined ? "Manuelle Grundmenge" : config.base_key === "VOLUME" ? "Handeingabe erforderlich" : "Gespeicherte Einheitsbasis"}</small>
                  {baseInvalid && <small role="alert" className="error-text">{quantityMessage(baseLabel)}</small>}</div>
                </td>{config.consumption_recorded && <td data-label="Verbrauch"><div className="grid gap-2"><input aria-label={useLabel} type="text" inputMode="decimal" value={use} aria-invalid={useInvalid}
                  onChange={event => editSlice(config, row, "consumption", event.target.value)} /><small>{override?.consumption !== undefined ? "Manueller Verbrauch" : "Automatische Zählerbasis"}</small>
                  {useInvalid && <small role="alert" className="error-text">{quantityMessage(useLabel)}</small>}</div></td>}
                <td data-label="Quelle / Hinweis"><BreakableText>{row.reason || "—"}</BreakableText></td></tr>;
              })}</tbody></DataTable>
            {config.slices.some(slice => !source.rows.some(row => sliceKey(row) === sliceKey(slice))) && <Notice tone="error">Gespeicherte Handwerte passen nicht mehr zu den Zeiträumen. <button className="btn" type="button" onClick={() => update(config, { slices: [] })}>Heizhandwerte zurücksetzen</button></Notice>}
          </>}
        </>}
      </fieldset>;
    })}
  </section>;
}

const suggestions = ["HEIZUNG", "WARMWASSER"];

export function MeterType({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const id = useId();
  const wrapper = useRef<HTMLLabelElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLSpanElement>(null);
  const [active, setActive] = useState<number | null>(null);
  const open = active !== null;
  const close = () => setActive(null);
  function choose(index: number) {
    onChange(suggestions[index]);
    close();
  }
  function place(initial = false) {
    const field = input.current!;
    return placePopup(field, list.current!, { width: field.getBoundingClientRect().width, overflow: "scroll", initial });
  }
  useAnchoredPopup(open, input, list, wrapper, {
    place, close, start: () => {
      const fits = positionWithRetry(input.current!, list.current!, place);
      if (!fits) close();
      return fits;
    },
  });
  return <label ref={wrapper}>Zählertyp
    <input ref={input} type="text" role="combobox" aria-label="Zählertyp" autoComplete="off"
      aria-autocomplete="list" aria-expanded={open} aria-controls={open ? id : undefined}
      aria-activedescendant={open && active >= 0 ? id + active : undefined}
      value={value} onChange={event => { onChange(event.target.value); setActive(-1); }}
      onClick={() => setActive(-1)} onBlur={close}
      onKeyDown={event => {
        if (event.nativeEvent.isComposing) return;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          const down = event.key === "ArrowDown";
          setActive(!open || active < 0 ? (down ? 0 : suggestions.length - 1)
            : (active + (down ? 1 : -1) + suggestions.length) % suggestions.length);
        } else if (open && event.key === "Escape") close();
        else if (open && active >= 0 && event.key === "Enter") choose(active);
        else return;
        event.preventDefault();
        event.stopPropagation();
      }} />
    {open && <span ref={list} id={id} role="listbox" aria-label="Vorschläge für Zählertyp" className="ui-select-list"
      popover={typeof HTMLElement.prototype.showPopover === "function" ? "manual" : undefined}
      onMouseDown={event => event.preventDefault()}>
      {suggestions.map((option, index) => <span key={option} id={id + index} role="option"
        aria-selected={value === option} data-active={index === active} className="ui-select-option"
        onPointerMove={() => setActive(index)} onClick={event => { event.preventDefault(); choose(index); }}>
        {meterTypeLabel(option)}
      </span>)}
    </span>}
  </label>;
}
