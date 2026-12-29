import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { personName } from "../lib/personName";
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
import { PersonForm, type PersonSaveRefusal } from "../components/PersonForm";
import { useFormOpener } from "../components/openForm";
import { ListState } from "../components/ui/list-state";
import { ApiError, errorMessage } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { headerRow } from "../lib/utils";
import { BreakableText } from "../components/ui/BreakableText";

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
  const [error, setError] = useState<PersonSaveRefusal | null>(null);
  const [showForm, setShowForm] = useState(false);
  const { formRef, press: pressOpener } = useFormOpener(showForm);
  const [editing, setEditing] = useState<Person | null>(null);
  const [opening, setOpening] = useState(0);
  const [saving, setSaving] = useState(false);
  const [success, setSuccess] = useState<string | null>(null);

  const [lastQuery, setLastQuery] = useState(page.query);
  if (page.query !== lastQuery || (success && page.error)) {
    setLastQuery(page.query);
    setSuccess(null);
  }

  function openCreate(button: HTMLElement) {
    setSuccess(null);
    if (!canWrite || pressOpener(button, showForm && !editing)) return;
    setError(null);
    setEditing(null);
    setOpening(n => n + 1);
    setShowForm(true);
  }

  function openEdit(p: Person, button: HTMLElement) {
    setSuccess(null);
    if (!canWrite || !p.can_prepare || pressOpener(button, showForm && editing?.id === p.id)) return;
    setError(null);
    setEditing(p);
    setOpening(n => n + 1);
    setShowForm(true);
  }

  async function handleSubmit(body: PersonCreate) {
    if (!canWrite) return;
    setSuccess(null);
    setSaving(true);
    setError(null);
    try {
      if (editing) {
        await updatePerson(editing.id, body);
      } else {
        await createPerson(body);
      }
      if (!active.current) return;
      setSuccess("Person gespeichert.");
      setShowForm(false);
      setEditing(null);
      reload();
    } catch (err) {
      if (!active.current) return;
      setError({ message: errorMessage(err), field: err instanceof ApiError ? (err.payload as { field?: string } | undefined)?.field : undefined });
    } finally {
      if (active.current) setSaving(false);
    }
  }

  return (
    <div className="paged-list grid gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2" style={{ overflowAnchor: "none" }}>
      <div className={headerRow}>
        <h1>Personen</h1>
        {canWrite && <button className="btn btn--primary" onClick={event => openCreate(event.currentTarget)}>
          + Neue Person
        </button>}
      </div>

      <ListSearch label="Personen suchen" initialValue={page.query} onSearch={page.setQuery} />

      {canWrite && showForm && (
        <div ref={formRef}>
          <PersonForm key={opening} person={editing} saving={saving} error={error} onSubmit={handleSubmit}
            onCancel={() => { setShowForm(false); setError(null); }} />
        </div>
      )}

      {success && !page.error && !error && <Notice tone="success" confirmation onClose={() => setSuccess(null)}>{success}</Notice>}
      <ListState flush loading={loading && !persons.length} error={page.error} retry={page.retry}
        empty={persons.length || error ? null : page.query ? "Keine Personen für diese Suche gefunden." : "Keine Personen vorhanden."} />
      {persons.length > 0 && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <DataTable wide="xl">
            <thead>
              <tr>
                <th>Name</th>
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
                      <BreakableText>{personName(p)}</BreakableText>
                    </Link>
                  </td>
                  <td><BreakableText>{p.email ?? "—"}</BreakableText></td>
                  <td><BreakableText>{p.phone ?? "—"}</BreakableText></td>
                  <td><BreakableText>{[p.zip_code, p.city].filter(Boolean).join(" ") || "—"}</BreakableText></td>
                  <td>
                    {canWrite && <div className="actions justify-end">
                      <button className="btn btn--small" disabled={!p.can_prepare} onClick={event => openEdit(p, event.currentTarget)}>Bearbeiten</button>
                    </div>}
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
