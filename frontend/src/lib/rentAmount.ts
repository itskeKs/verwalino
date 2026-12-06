import { parseGermanAmount } from "./germanAmount";

// Normalize form input only; rent and cost calculations stay in the backend. Rents, advances and costs are never negative.
export function rentAmount(value: string): string | null {
  return value.trim().startsWith("-") ? null : parseGermanAmount(value);
}
