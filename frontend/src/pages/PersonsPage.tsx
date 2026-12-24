import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
/**
 * Persons list page -- shows all Personen with inline creation/editing.
 */

import { useHistoryPagedList } from "../lib/useHistoryPagedList";
import { useListReturnState } from "../lib/listNavigation";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { createPerson, updatePerson } from "../api/endpoints";
import type { Person, PersonCreate } from "../api/types";
import { usePagedList } from "../hooks/usePagedList";
import { ListSearch, MoreResults } from "../components/ListSearch";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { headerRow } from "../lib/utils";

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

export function PersonsPage() {
  const page = useHistoryPagedList<Person>("/api/persons/page", { keepOnReload: true });
  return <Persons key={page.accessDenied ? "denied" : "available"} page={page} />;
}

function Persons({ page }: { page: ReturnType<typeof usePagedList<Person>> }) {
  const listReturnState = useListReturnState();
  const { session } = useAuth();
  const canWrite = !page.accessDenied && (session?.role === "OWNER_ADMIN" || session?.role === "CLERK");
  const active = useRef(false);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const persons = page.items;
  const reload = page.reload;
  const loading = page.loading;
  const [error, setError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [editId, setEditId] = useState<string | null>(null);
  const [form, setForm] = useState<PersonFormData>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const [success, setSuccess] = useState<string | null>(null);

  const [lastQuery, setLastQuery] = useState(page.query);
  if (page.query !== lastQuery || (success && page.error)) {
    setLastQuery(page.query);
    setSuccess(null);
  }

  function openCreate() {
    setSuccess(null);
    if (!canWrite) return;
    setEditId(null);
    setForm(EMPTY_FORM);
    setShowForm(true);
  }

  function openEdit(p: Person) {
    setSuccess(null);
    if (!canWrite || !p.can_prepare) return;
    setEditId(p.id);
    setForm({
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
    });
    setShowForm(true);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!canWrite) return;
    setSuccess(null);
    setSaving(true);
    setError(null);
    try {
      const body: PersonCreate = {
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
      };
      if (editId) {
        await updatePerson(editId, body);
      } else {
        await createPerson(body);
      }
      if (!active.current) return;
      setSuccess("Person gespeichert.");
      setShowForm(false);
      setEditId(null);
      reload();
    } catch (err) {
      if (!active.current) return;
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(String(err));
      }
    } finally {
      if (active.current) setSaving(false);
    }
  }

  return (
    <div className="paged-list grid gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2" style={{ overflowAnchor: "none" }}>
      <div className={headerRow}>
        <h1>Personen</h1>
        {canWrite && <button className="btn btn--primary" onClick={openCreate}>
          + Neue Person
        </button>}
      </div>

      <ListSearch label="Personen suchen" initialValue={page.query} onSearch={page.setQuery}
        state={{
          loading: loading && !persons.length,
          error: page.error,
          retry: page.retry,
          empty: persons.length || error ? null : page.query ? "Keine Personen für diese Suche gefunden." : "Keine Personen vorhanden.",
        }} />
      {error && <Notice tone="error">{error}</Notice>}

      {canWrite && showForm && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>{editId ? "Person bearbeiten" : "Neue Person anlegen"}</h2>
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

            <div className="actions form-full-width">
              <button type="submit" className="btn btn--primary" disabled={saving}>
                {saving ? "Speichern…" : "Speichern"}
              </button>
              <button type="button" className="btn" onClick={() => setShowForm(false)}>
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {success && !page.error && !error && <Notice tone="success" sticky onClose={() => setSuccess(null)}>{success}</Notice>}
      {persons.length > 0 && (
        <div className="card grid gap-4 [&>*]:!my-0 paged-table">
          <DataTable>
            <thead>
              <tr>
                <th>Name</th>
                <th>Firma</th>
                <th>E-Mail</th>
                <th>Telefon</th>
                <th>Ort</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {persons.map((p) => (
                <tr key={p.id}>
                  <td>
                    <Link to={`/personen/${p.id}`} state={listReturnState} className="link">
                      {p.first_name} {p.last_name}
                    </Link>
                  </td>
                  <td>{p.company_name ?? "—"}</td>
                  <td>{p.email ?? "—"}</td>
                  <td>{p.phone ?? "—"}</td>
                  <td>{[p.zip_code, p.city].filter(Boolean).join(" ") || "—"}</td>
                  <td>
                    {canWrite && <button className="btn btn--small" disabled={!p.can_prepare} onClick={() => openEdit(p)}>
                      Bearbeiten
                    </button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </div>
      )}
      <MoreResults available={!!page.nextCursor && !page.error} loading={loading} onMore={() => void page.loadMore()} />
    </div>
  );
}
