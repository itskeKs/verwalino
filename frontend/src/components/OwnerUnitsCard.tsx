import { ListState } from "./ui/list-state";
import { DataTable } from "./ui/table";
import { Select } from "./ui/select";
/**
 * "Eigentümer von Einheiten" on the person page: the units a person owns and the way to assign one more.
 * The ownership table stays the one source of truth: choosing a unit opens that unit's existing
 * ownership form (see lib/ownershipEntry.ts), it does not write anything itself.
 */
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { listOwnership, listProperties, listUnits } from "../api/endpoints";
import type { OwnershipRecord, Property, Unit } from "../api/types";
import { formatDate } from "../lib/format";
import { formatMeaShare } from "../lib/mea";
import { assignsOwners, ownershipEntryPath } from "../lib/ownershipEntry";
import { BreakableText } from "./ui/BreakableText";

interface Loaded {
  ownerships: OwnershipRecord[];
  units: Unit[];
  properties: Property[];
}

const collator = new Intl.Collator("de", { numeric: true });

export function OwnerUnitsCard({ ownerProfileIds, canAssign }: { ownerProfileIds: string[]; canAssign: boolean }) {
  const navigate = useNavigate();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [revision, setRevision] = useState(0);
  const [failed, setFailed] = useState(false);
  const [unitId, setUnitId] = useState("");

  useEffect(() => {
    let current = true;
    Promise.all([listOwnership(), listUnits(), listProperties()])
      .then(([ownerships, units, properties]) => { if (current) setLoaded({ ownerships, units, properties }); })
      .catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [revision]);

  function assign(event: React.FormEvent) {
    event.preventDefault();
    const unit = loaded?.units.find(candidate => candidate.id === unitId);
    if (unit) navigate(ownershipEntryPath(unit.property_id, unit.id, ownerProfileIds[0]));
  }

  const unitsById = new Map((loaded?.units ?? []).map(unit => [unit.id, unit]));
  const propertiesById = new Map((loaded?.properties ?? []).map(property => [property.id, property]));
  const owned = (loaded?.ownerships ?? [])
    .filter(row => ownerProfileIds.includes(row.owner_profile_id) && !row.corrected_at)
    .sort((a, b) => a.valid_from.localeCompare(b.valid_from));
  const groups = (loaded?.properties ?? [])
    .filter(property => assignsOwners(property.management_type))
    .sort((a, b) => collator.compare(a.name, b.name))
    .map(property => ({
      property,
      units: (loaded?.units ?? []).filter(unit => unit.property_id === property.id)
        .sort((a, b) => collator.compare(a.number, b.number)),
    }))
    .filter(group => group.units.length > 0);

  return (
    <section className="card grid gap-4 [&>*]:!my-0" aria-labelledby="owner-units-heading">
      <h2 id="owner-units-heading">Eigentümer von Einheiten</h2>
      <ListState flush loading={!loaded && !failed} error={failed ? "Die Einheiten und das Eigentum konnten nicht geladen werden." : null}
        retry={() => { setFailed(false); setRevision(value => value + 1); }}
        empty={owned.length ? null : "Für Sie ist keine Einheit sichtbar, die dieser Person als Eigentümer zugeordnet ist."} />
      {loaded && owned.length > 0 && (
        <DataTable>
            <thead>
              <tr><th>Einheit</th><th>Von</th><th>Bis</th><th>MEA-Anteil</th></tr>
            </thead>
            <tbody>
              {owned.map(row => {
                const unit = unitsById.get(row.unit_id);
                const property = unit && propertiesById.get(unit.property_id);
                return (
                  <tr key={row.id}>
                    <td>
                      {unit && property ? (
                        <Link to={`/objekte/${unit.property_id}/einheiten/${unit.id}`} className="link">
                          Einheit <BreakableText>{unit.number}</BreakableText> · <BreakableText>{property.name}</BreakableText>
                        </Link>
                      ) : "Einheit (Bezeichnung nicht verfügbar)"}
                    </td>
                    <td><span className="whitespace-nowrap">{formatDate(row.valid_from)}</span></td>
                    <td><span className="whitespace-nowrap">{row.valid_to ? formatDate(row.valid_to) : "offen"}</span></td>
                    <td><span className="whitespace-nowrap">{formatMeaShare(row.mea_share)}</span></td>
                  </tr>
                );
              })}
            </tbody>
          </DataTable>
      )}
      {loaded && canAssign && (
        <form onSubmit={assign} className="select-caption-grid form-grid">
          <label>
            Einheit *
            <Select aria-label="Einheit *" required value={unitId} onChange={event => setUnitId(event.target.value)}>
              <option value="">Einheit wählen</option>
              {groups.map(({ property, units }) => (
                <optgroup key={property.id} label={property.name}>
                  {units.map(unit => (
                    <option key={unit.id} value={unit.id}>
                      Einheit {unit.number} · {property.name}{unit.location ? ` · ${unit.location}` : ""}
                    </option>
                  ))}
                </optgroup>
              ))}
            </Select>
          </label>
          <p className="muted form-full-width">
            Weiter zum Eigentum der Einheit: Dort tragen Sie ein, ab wann die Person Eigentümer ist und mit welchem MEA-Anteil.
          </p>
          <div className="actions form-full-width">
            <button type="submit" className="btn btn--primary">Eigentum zuordnen</button>
          </div>
        </form>
      )}
    </section>
  );
}
