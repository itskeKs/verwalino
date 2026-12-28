import { useState } from "react";
import { Notice } from "./ui/notice";
import type { Person, PersonCreate } from "../api/types";

/**
 * The form of a person: „Neue Person anlegen“ and „Person bearbeiten“, one set of fields and refusals for the person list
 * and the person's own page. The page owns the request, its errors and the confirmation; this form owns the entries
 * and shows the refusal of the save where it was pressed.
 * Mount it with a new `key` per opening, so that every opening starts from the saved values.
 */
interface PersonFormData {
  first_name: string;
  last_name: string;
  company_name: string;
  email: string;
  phone: string;
  street: string;
  zip_code: string;
  city: string;
  iban: string;
  bic: string;
  bank_name: string;
}

const EMPTY_FORM: PersonFormData = {
  first_name: "",
  last_name: "",
  company_name: "",
  email: "",
  phone: "",
  street: "",
  zip_code: "",
  city: "",
  iban: "",
  bic: "",
  bank_name: "",
};

function formOf(p: Person | null): PersonFormData {
  if (!p) return EMPTY_FORM;
  return {
    first_name: p.first_name,
    last_name: p.last_name,
    company_name: p.company_name ?? "",
    email: p.email ?? "",
    phone: p.phone ?? "",
    street: p.street,
    zip_code: p.zip_code,
    city: p.city,
    iban: p.iban ?? "",
    bic: p.bic ?? "",
    bank_name: p.bank_name ?? "",
  };
}

export function PersonForm({ person, saving, error, onSubmit, onCancel }: {
  /** The person to edit, or `null` for a new one. */
  person: Person | null;
  saving: boolean;
  /** Why the last save was refused. */
  error: string | null;
  onSubmit: (body: PersonCreate) => void;
  onCancel: () => void;
}) {
  const [form, setForm] = useState<PersonFormData>(() => formOf(person));

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    onSubmit({
      first_name: form.first_name,
      last_name: form.last_name,
      company_name: form.company_name || undefined,
      email: form.email || undefined,
      phone: form.phone || undefined,
      street: form.street,
      zip_code: form.zip_code,
      city: form.city,
      iban: form.iban || undefined,
      bic: form.bic || undefined,
      bank_name: form.bank_name || undefined,
    });
  }

  return (
    <div className="card grid gap-4 [&>*]:!my-0">
      <h2>{person ? "Person bearbeiten" : "Neue Person anlegen"}</h2>
      <form onSubmit={handleSubmit} className="form-grid">
        <label>
          Vorname
          <input
            type="text"
            value={form.first_name}
            onChange={(e) => setForm({ ...form, first_name: e.target.value })}
          />
        </label>
        <label>
          Nachname *
          <input
            type="text"
            required
            value={form.last_name}
            onChange={(e) => setForm({ ...form, last_name: e.target.value })}
          />
        </label>
        <label>
          Firma
          <input
            type="text"
            value={form.company_name}
            onChange={(e) => setForm({ ...form, company_name: e.target.value })}
          />
        </label>
        <label>
          E-Mail
          <input
            type="email"
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
          />
        </label>
        <label>
          Telefon
          <input
            type="tel"
            value={form.phone}
            onChange={(e) => setForm({ ...form, phone: e.target.value })}
          />
        </label>
        <label>
          Straße
          <input
            type="text"
            value={form.street}
            onChange={(e) => setForm({ ...form, street: e.target.value })}
          />
        </label>
        <label>
          PLZ
          <input
            type="text"
            value={form.zip_code}
            onChange={(e) => setForm({ ...form, zip_code: e.target.value })}
          />
        </label>
        <label>
          Stadt
          <input
            type="text"
            value={form.city}
            onChange={(e) => setForm({ ...form, city: e.target.value })}
          />
        </label>

        <div className="form-full-width border-t pt-4">
          <strong className="text-sm text-muted-foreground">Bankdaten (optional)</strong>
        </div>
        <label>
          IBAN
          <input
            type="text"
            value={form.iban}
            onChange={(e) => setForm({ ...form, iban: e.target.value })}
          />
        </label>
        <label>
          BIC
          <input
            type="text"
            value={form.bic}
            onChange={(e) => setForm({ ...form, bic: e.target.value })}
          />
        </label>
        <label>
          Bankname
          <input
            type="text"
            value={form.bank_name}
            onChange={(e) => setForm({ ...form, bank_name: e.target.value })}
          />
        </label>

        {error && <div className="form-full-width"><Notice tone="error" inView>{error}</Notice></div>}
        <div className="actions form-full-width">
          <button type="submit" className="btn btn--primary" disabled={saving}>
            {saving ? "Speichern…" : "Speichern"}
          </button>
          <button type="button" className="btn" onClick={onCancel}>
            Abbrechen
          </button>
        </div>
      </form>
    </div>
  );
}
