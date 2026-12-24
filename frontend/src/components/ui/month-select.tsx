import type { ComponentPropsWithoutRef } from "react";
import { Select } from "./select";

const months = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];

export function MonthSelect({ label, ...props }: Omit<ComponentPropsWithoutRef<typeof Select>, "children"> & { label: string }) {
  return <label className="select-caption-stack">{label}
    <Select {...props}>
      {months.map((name, index) => <option key={name} value={index + 1}>{name}</option>)}
    </Select>
  </label>;
}
