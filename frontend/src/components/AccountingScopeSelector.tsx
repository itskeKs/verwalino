import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { managementLabel } from "../lib/domainLabels";
import { formatDate } from "../lib/format";
import { api } from "../api/client";
import { SearchChoice } from "./SearchChoice";

interface ScopeChoice {
  id: string; property_id?: string; label: string; scope_type: string; valid_from: string; valid_to: string | null;
}

const rightNames = { read: "Lesen", prepare: "Vorbereiten", export: "Exportieren" } as const;

/** What a page tells when no scope is on offer at all: who creates one and which right makes it selectable there. */
function NoScopeHint({ capability }: { capability: "prepare" | "read" | "export" }) {
  return <>Es steht kein Abrechnungskreis zur Auswahl, den Sie hier verwenden dürfen. Ein Administrator legt ihn unter <Link to="/berechtigungen/teamrechte" className="link underline">Teamrechte</Link> mit „Bereich anlegen“ an und erteilt Ihnen das Recht „{rightNames[capability]}“.</>;
}

/** Explicit financial context; the server filters by the required live capability. */
export function AccountingScopeSelector({ propertyId, value, onChange, kind, capability = "prepare", onValidityChange, label = "Abrechnungskreis", explainNone = false }: {
  propertyId?: string; value?: string | null;
  /** The selected scope includes its type and property when available. */
  onChange: (id: string | null, scopeType?: string | null, scopePropertyId?: string | null) => void;
  onValidityChange?: (valid: boolean) => void;
  /** Names the field where a page shows two selectors, so that a message can point at one of them. */
  label?: string;
  /** Tell where scopes come from when nothing at all is on offer; without it an empty list stays silent. */
  explainNone?: boolean;
  kind?: "WEG" | "MIET"; capability?: "prepare" | "read" | "export";
}) {
  const [selected, setSelected] = useState<ScopeChoice | null>(null);
  const [error, setError] = useState<string | null>(null);
  const matches = selected?.id === value && (!propertyId || selected?.property_id === propertyId)
    && (!kind || selected?.scope_type === kind);
  const valid = !value || (matches && (!error) && (capability !== "prepare" || !!propertyId));
  useEffect(() => { onValidityChange?.(valid); }, [valid, onValidityChange]);
  useEffect(() => {
    if (!value || matches || (capability === "prepare" && !propertyId)) return;
    let current = true;
    api.get<ScopeChoice>(`/api/accounting-scopes/${encodeURIComponent(value)}?capability=${capability}`).then(item => {
      if (!current) return;
      if ((propertyId && item.property_id !== propertyId) || (kind && item.scope_type !== kind)) {
        setError("Der übernommene Abrechnungskreis passt nicht zur Auswahl. Bitte neu wählen.");
        return;
      }
      setSelected(item);
      setError(null);
    }).catch(() => { if (current) setError("Abrechnungskreis nicht verfügbar. Bitte die Berechtigung prüfen oder neu wählen."); });
    return () => { current = false; };
  }, [value, matches, propertyId, kind, capability]);
  if (!propertyId && capability === "prepare") return null;
  const query = new URLSearchParams({ capability, financial_creation: "true" });
  if (propertyId) query.set("property_id", propertyId);
  if (kind) query.set("scope_type", kind);
  return <div className="min-w-0"><SearchChoice<ScopeChoice>
    endpoint={`/api/accounting-scopes/page?${query}`}
    label={label} none={explainNone ? <NoScopeHint capability={capability} /> : undefined}
    value={value ? (matches && selected ? selected : {
      id: value, label: error ? "Übernommener Kreis nicht verfügbar – bitte neu wählen" : "Abrechnungskreis wird geprüft…",
      scope_type: "", valid_from: "", valid_to: null,
    }) : null}
    onChange={item => { setError(null); setSelected(item); onChange(item?.id ?? null, item?.scope_type ?? null, item?.property_id ?? null); }}
    display={item => !item.valid_from ? item.label : `${item.label} · ${managementLabel(item.scope_type)} · ${formatDate(item.valid_from)} – ${item.valid_to ? formatDate(item.valid_to) : "offen"}`}
  />{error && <p role="alert" className="error-text">{error}</p>}</div>;
}
