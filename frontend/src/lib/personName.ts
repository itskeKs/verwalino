/** The name parts of a person as the server answers them. */
export interface NamedPerson { first_name?: string | null; last_name?: string | null; company_name?: string | null }

/**
 * What a person is called in every list, picker, heading and sentence: „Vorname Nachname“, and for a company its name with
 * the contact after it, „Müller Hausbau GmbH (Zacharias Zimmer)“. A company name of blanks only is none.
 *
 * It is the twin of `person_name` in backend/app/repositories/person_repo.py, which also orders the lists; both are held to
 * the cases of backend/tests/person_names.json. A page never joins the name parts itself (lib/personName.test.ts).
 */
export function personName(person: NamedPerson | null | undefined, missing = "—"): string {
  const company = person?.company_name?.trim() ?? "";
  const contact = `${person?.first_name?.trim() ?? ""} ${person?.last_name?.trim() ?? ""}`.trim();
  return (company && contact ? `${company} (${contact})` : company || contact) || missing;
}
