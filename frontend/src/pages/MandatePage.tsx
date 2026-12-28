import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { ListState } from "../components/ui/list-state";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Mandate -- Verwaltungsmandate (Verwalteraufträge) der Organisation.
 *
 * Liste + Anlegen (nur OWNER_ADMIN). Ein Mandat ist der Auftrag/Vertrag, unter
 * dem die Verwaltung für einen Auftraggeber tätig wird (WEG / Miet / SEV).
 */

import { useEffect, useState, useCallback } from "react";
import { formatDate } from "../lib/format";
import { Link } from "react-router-dom";
import { Plus } from "lucide-react";
import { listMandates, createMandate } from "../api/endpoints";
import type { Mandate, MandateCreate } from "../api/types";
import { errorMessage } from "../api/client";
import { useFormOpener } from "../components/openForm";
import { useAuth } from "../auth/useAuth";
import { Card, CardContent } from "../components/ui/card";
import { Button } from "../components/ui/button";
import { Badge, type BadgeTone } from "../components/ui/badge";
import { headerRow } from "../lib/utils";
import { BreakableText } from "../components/ui/BreakableText";

const TYPE_LABELS: Record<Mandate["mandate_type"], string> = {
  WEG: "WEG-Verwaltung",
  MIET: "Mietverwaltung",
  SEV: "Sondereigentum (SEV)",
};

const TYPE_TONES: Record<Mandate["mandate_type"], BadgeTone> = {
  WEG: "primary",
  MIET: "success",
  SEV: "warning",
};

function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

function emptyForm(): MandateCreate {
  return { mandate_type: "WEG", label: "", start_date: todayIso(), end_date: null };
}

export function MandatePage() {
  const { session } = useAuth();
  const isAdmin = session?.role === "OWNER_ADMIN";

  const [mandates, setMandates] = useState<Mandate[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<MandateCreate>(emptyForm());
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const { formRef, press: pressOpener } = useFormOpener(showForm);

  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    listMandates()
      .then(setMandates)
      .catch((err) => setError(errorMessage(err)))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  function openCreate(button: HTMLElement) {
    if (pressOpener(button, showForm)) return;
    setForm(emptyForm());
    setFormError(null);
    setShowForm(true);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setFormError(null);
    try {
      await createMandate({ ...form, end_date: form.end_date || null });
      setShowForm(false);
      reload();
    } catch (err) {
      setFormError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="grid gap-6">
      <div className={headerRow}>
        <h1>Mandate</h1>
        {isAdmin && (
          <Button onClick={event => openCreate(event.currentTarget)}>
            <Plus className="h-4 w-4" />
            Neues Mandat
          </Button>
        )}
      </div>

      <p className="max-w-3xl text-sm text-muted-foreground">
        Ein Mandat ist der Verwaltungsauftrag, unter dem Sie für eine:n
        Auftraggeber:in tätig werden — als <strong>WEG-Verwaltung</strong>,{" "}
        <strong>Mietverwaltung</strong> oder <strong>Sondereigentumsverwaltung</strong>.
        Kostenpositionen und Abrechnungen können einem Mandat zugeordnet werden.
      </p>



      {showForm && (
        <Card>
          <CardContent className="p-5">
            <div ref={formRef}>
              <h2>Neues Mandat anlegen</h2>
              <form onSubmit={handleSubmit} className="select-caption-grid form-grid">
                <label>
                  Art des Mandats *
                  <Select
                    required
                    value={form.mandate_type}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        mandate_type: e.target.value as Mandate["mandate_type"],
                      })
                    }
                  >
                    <option value="WEG">WEG-Verwaltung</option>
                    <option value="MIET">Mietverwaltung</option>
                    <option value="SEV">Sondereigentumsverwaltung (SEV)</option>
                  </Select>
                </label>
                <label>
                  Bezeichnung
                  <input
                    type="text"
                    placeholder="z. B. WEG Hauptstr. 5"
                    value={form.label}
                    onChange={(e) => setForm({ ...form, label: e.target.value })}
                  />
                </label>
                <label>
                  Beginn *
                  <DateField
                    required
                    value={form.start_date}
                    onChange={(e) =>
                      setForm({ ...form, start_date: e.target.value || todayIso() })
                    }
                  />
                </label>
                <label>
                  Ende (optional)
                  <DateField
                    value={form.end_date ?? ""}
                    onChange={(e) =>
                      setForm({ ...form, end_date: e.target.value || null })
                    }
                  />
                </label>
                {formError && <div className="form-full-width"><Notice tone="error" inView>{formError}</Notice></div>}
                <div className="actions form-full-width">
                  <Button type="submit" disabled={saving}>
                    {saving ? "Speichern…" : "Mandat anlegen"}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => setShowForm(false)}
                  >
                    Abbrechen
                  </Button>
                </div>
              </form>
            </div>
          </CardContent>
        </Card>
      )}

      <ListState flush loading={loading} error={error} retry={reload} empty={mandates.length ? null : "Keine Mandate vorhanden."} />
      {!loading && !error && mandates.length > 0 && (
        <Card>
          <CardContent className="p-0">
            <DataTable wide="xl">
                <thead>
                  <tr>
                    <th>Art</th>
                    <th>Bezeichnung</th>
                    <th>Beginn</th>
                    <th>Ende</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {mandates.map((m) => (
                    <tr key={m.id}>
                      <td>
                        <Badge tone={TYPE_TONES[m.mandate_type]}>
                          {TYPE_LABELS[m.mandate_type]}
                        </Badge>
                      </td>
                      <td><BreakableText>{m.label || "—"}</BreakableText></td>
                      <td>{formatDate(m.start_date)}</td>
                      <td>
                        {m.end_date ? formatDate(m.end_date) : "laufend"}
                      </td>
                      <td>
                        <Link to={`/mandate/${m.id}`} className="btn btn--small">
                          Öffnen
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </DataTable>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
