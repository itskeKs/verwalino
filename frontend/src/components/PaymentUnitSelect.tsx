import { Select } from "./ui/select";
import type { Unit } from "../api/types";

/** The „Einheit“ select of an owner payment: the units the owner held in the payment's property, or „Nicht angegeben“ (#1124). */
export function PaymentUnitSelect({ units, value, disabled, className, onChange }: {
  units: Unit[];
  value: string;
  disabled?: boolean;
  className?: string;
  onChange: (unit: string) => void;
}) {
  return <label className={`select-caption-stack ${className ?? ""}`}>
    Einheit
    <Select aria-label="Einheit" value={value} disabled={disabled} onChange={event => onChange(event.target.value)}>
      <option value="">Nicht angegeben</option>
      {units.map(unit => <option key={unit.id} value={unit.id}>{unit.number}</option>)}
    </Select>
  </label>;
}
