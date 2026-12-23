import { APPORTIONABILITY_LABELS, toDbApportionability } from "../lib/costVocabulary";

export function ApportionabilityOptions({ databaseValues = false }: { databaseValues?: boolean }) {
  return Object.entries(APPORTIONABILITY_LABELS).map(([value, label]) => (
    <option key={value} value={databaseValues ? toDbApportionability(value) : value}>
      {label}
    </option>
  ));
}
