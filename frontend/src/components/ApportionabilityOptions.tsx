import { apportionabilityLabel } from "../lib/domainLabels";
import { APPORTIONABILITY_LABELS, toDbApportionability } from "../lib/costVocabulary";

export function ApportionabilityOptions({ databaseValues = false }: { databaseValues?: boolean }) {
  return Object.keys(APPORTIONABILITY_LABELS).map((value) => (
    <option key={value} value={databaseValues ? toDbApportionability(value) : value}>
      {apportionabilityLabel(value)}
    </option>
  ));
}
