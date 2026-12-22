import { Select } from "./ui/select";
import { useEffect, useState } from 'react';
import { formatMoney, centsFromDecimal, formatDate } from '../lib/format';
import { listCostEntries, listRegisterEntries } from '../api/endpoints';
import type { CostEntry, RegisterEntry } from '../api/types';
import { reserveCostOptions, reserveResolutionOptions } from '../lib/reserveEvidence';

export function ReserveEvidenceFields({ propertyId, cost, register, onChange, required = true }: {
  propertyId?: string; cost: string; register: string;
  onChange: (cost: string, register: string) => void; required?: boolean;
}) {
  const [sources, setSources] = useState<{ costs: CostEntry[]; register: RegisterEntry[] } | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setSources(null); setError('');
    if (propertyId) Promise.all([listCostEntries({ property_id: propertyId }), listRegisterEntries(propertyId)])
      .then(([costs, register]) => { if (active) setSources({ costs, register }); })
      .catch(() => { if (active) setError('Belege konnten nicht geladen werden. Bitte öffnen Sie das Formular erneut.'); });
    return () => { active = false; };
  }, [propertyId]);
  return <div className="select-caption-grid form-grid form-full-width reserve-evidence-fields" data-reserve-evidence>
    <p className="form-full-width">Bitte verknüpfen Sie vor dem Buchen einen bestätigten Kostenbeleg und einen angenommenen Beschluss aus der Beschluss-Sammlung.</p>
    {error && <p role="alert" className="error-text form-full-width">{error}</p>}
    <label>Bestätigter Kostenbeleg{required ? ' *' : ''}<Select aria-label={`Bestätigter Kostenbeleg${required ? ' *' : ''}`} required={required} disabled={!sources} value={cost} onChange={e => onChange(e.target.value, register)}>
      <option value="">Bitte wählen</option>{sources && reserveCostOptions(sources.costs, cost).map(row => <option key={row.id} value={row.id}>{row.document_number || formatDate(row.invoice_date)} · {formatMoney(centsFromDecimal(row.gross_amount))}</option>)}
    </Select></label>
    <label>Beschluss-Sammlung{required ? ' *' : ''}<Select aria-label={`Beschluss-Sammlung${required ? ' *' : ''}`} required={required} disabled={!sources} value={register} onChange={e => onChange(cost, e.target.value)}>
      <option value="">Bitte wählen</option>{sources && reserveResolutionOptions(sources.register, register).map(row => <option key={row.id} value={row.id}>Nr. {row.sequence_number} · {row.wording.slice(0, 120)}</option>)}
    </Select></label>
  </div>;
}
