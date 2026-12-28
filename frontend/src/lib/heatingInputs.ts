import { useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { getHeatingConsumption } from "../api/endpoints";
import type { HeatingBaseKey, HeatingConfig, HeatingConsumptionCandidate, HeatingSlice } from "../api/types";
import { ANY_DECIMALS, parseGermanQuantity, quantityInputValue, quantityMessage } from "./germanAmount";

type CandidateState = { rows: HeatingConsumptionCandidate[]; error: string | null; loading: boolean };
// The state of a heating form holds the text of its fields: what the user typed, or a stored quantity in the German format
// (`heatingConfigsForInput`). `heatingPayload` reads the text back with the one German number parser, so a typed `1.234,5`
// is sent as `1234.5` and a text the parser refuses is never sent.
/** Whether a typed quantity is one the parser reads; a value that comes from the API instead (`apiQuantityValid`) is checked as stored. */
export const quantityValid = (text: string) => parseGermanQuantity(text) !== null;
const apiQuantityValid = (value: string | null | undefined) => value != null && /^\d+(?:\.\d+)?$/.test(value);
/** Whether a field holds a quantity: its typed override, or the candidate's stored value where nothing was typed. */
const fieldValid = (typed: string | undefined, stored: string | null | undefined) =>
  typed !== undefined ? quantityValid(typed) : apiQuantityValid(stored);
export const sliceKey = (row: Pick<HeatingSlice, "unit_id" | "period_from" | "period_to">) => `${row.unit_id}/${row.period_from}/${row.period_to}`;
const requestKey = (runId: string, config: HeatingConfig) => JSON.stringify([runId, config.cost_entry_id, config.meter_type.trim(), config.base_key]);
// The server takes any decimal between 0.50 and 0.70 as the share (`HeatingConfigIn`), so the share has no limit of decimals.
export const fractionValid = (value: string) => /^0\.(?:[56]\d*|70*)$/.test(parseGermanQuantity(value, ANY_DECIMALS) ?? "");
export const seventy = (value: string) => /^0\.70*$/.test(parseGermanQuantity(value, ANY_DECIMALS) ?? "");

/** Candidate identity includes every GET parameter; obsolete responses cannot unlock actions. */
export function useHeatingCandidates(runId: string, configs: HeatingConfig[], enabled: boolean) {
  const [sources, setSources] = useState<Record<string, CandidateState>>({});
  const [retry, setRetry] = useState(0);
  const keys = JSON.stringify(enabled ? configs.filter(config => config.meter_type.trim()).map(config => requestKey(runId, config)) : []);
  useEffect(() => {
    let active = true;
    const requests: string[] = JSON.parse(keys);
    setSources(Object.fromEntries(requests.map(key => [key, { rows: [], error: null, loading: true }])));
    for (const key of requests) {
      const [id, costId, meterType, baseKey] = JSON.parse(key) as [string, string, string, HeatingBaseKey];
      getHeatingConsumption(id, costId, meterType, baseKey).then(rows => {
        if (active) setSources(previous => ({ ...previous, [key]: { rows, error: null, loading: false } }));
      }).catch((error: unknown) => {
        if (active) setSources(previous => ({ ...previous, [key]: { rows: [], error: errorMessage(error), loading: false } }));
      });
    }
    return () => { active = false; };
  }, [keys, retry]);
  function sourceFor(config: HeatingConfig): CandidateState | undefined { return sources[requestKey(runId, config)]; }
  const blocked = configs.some(config => {
    const source = sourceFor(config);
    if (!config.meter_type.trim() || !fractionValid(config.consumption_fraction) ||
        (config.mandatory_seventy_percent && !seventy(config.consumption_fraction)) ||
        !source || source.loading || source.error || !source.rows.length) return true;
    if (config.slices.some(slice => !source.rows.some(row => sliceKey(row) === sliceKey(slice)))) return true;
    return source.rows.some(row => {
      const override = config.slices.find(slice => sliceKey(slice) === sliceKey(row));
      return !fieldValid(override?.base_quantity, config.base_key === "VOLUME" ? null : row.base_quantity)
        || (config.consumption_recorded && !fieldValid(override?.consumption, row.consumption));
    });
  });
  return { sourceFor, blocked, retry: () => setRetry(previous => previous + 1) };
}

/** The saved heating configurations as the form shows them: every stored quantity in the German format. */
export function heatingConfigsForInput(configs: HeatingConfig[]): HeatingConfig[] {
  const shown = (value: string | undefined) => value === undefined ? undefined : quantityInputValue(value);
  return configs.map(config => ({ ...config, consumption_fraction: quantityInputValue(config.consumption_fraction),
    slices: config.slices.map(({ consumption, base_quantity, ...slice }) => ({ ...slice,
      ...(consumption !== undefined ? { consumption: shown(consumption)! } : {}),
      ...(base_quantity !== undefined ? { base_quantity: shown(base_quantity)! } : {}) })) }));
}

/** The text of a quantity field as the API takes it; a text the parser refuses is a defect of the caller, which blocks the actions first. */
function sent(label: string, text: string, decimals?: number | null): string {
  const quantity = parseGermanQuantity(text, decimals);
  if (quantity === null) throw new Error(quantityMessage(label, decimals));
  return quantity;
}

export function heatingPayload(configs: HeatingConfig[]): HeatingConfig[] {
  return configs.map(config => ({ ...config, meter_type: config.meter_type.trim(), consumption_fraction: sent("Verbrauchsanteil", config.consumption_fraction, ANY_DECIMALS),
    slices: config.slices.map(slice => ({ unit_id: slice.unit_id, period_from: slice.period_from, period_to: slice.period_to,
      ...(slice.base_quantity !== undefined ? { base_quantity: sent("Grundmenge", slice.base_quantity) } : {}),
      ...(config.consumption_recorded && slice.consumption !== undefined ? { consumption: sent("Heizverbrauch", slice.consumption) } : {}),
    })).filter(slice => slice.base_quantity !== undefined || slice.consumption !== undefined),
  }));
}
