import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Meetings list page -- Eigentümerversammlungen with property/status filter
 * and creation form.
 *
 * M8 Versammlung: meeting CRUD, status planned/held.
 * Supports ordentlich/ausserordentlich meeting types.
 */

import { useListReturnState } from "../lib/listNavigation";
import { useEffect, useState, useCallback } from "react";
import { Link, useSearchParams, useNavigate } from "react-router-dom";
import {
  listMeetings,
  createMeeting,
  listProperties,
} from "../api/endpoints";
import type {
  Meeting,
  MeetingCreate,
  Property,
} from "../api/types";
import { ApiError } from "../api/client";
import { formatDate } from "../lib/format";

const STATUS_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Alle Status" },
  { value: "PLANNED", label: "Geplant" },
  { value: "HELD", label: "Durchgeführt" },
];

const STATUS_LABELS: Record<string, string> = {
  PLANNED: "Geplant",
  HELD: "Durchgeführt",
};

const STATUS_CSS: Record<string, string> = {
  PLANNED: "badge--draft",
  HELD: "badge--confirmed",
};

const MEETING_TYPE_LABELS: Record<string, string> = {
  ORDENTLICH: "Ordentlich",
  AUSSERORDENTLICH: "Außerordentlich",
};

function makeEmptyForm(): MeetingCreate {
  return {
    property_id: "",
    meeting_date: "",
    meeting_type: "ORDENTLICH",
    location: "",
    invitation_text: null,
  };
}

export function MeetingsPage() {
  const listReturnState = useListReturnState();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<MeetingCreate>(makeEmptyForm());
  const [saving, setSaving] = useState(false);

  const propertyFilter = searchParams.get("property_id") ?? "";
  const statusFilter = searchParams.get("status") ?? "";

  const reload = useCallback(() => {
    setLoading(true);
    setLoadError(null);
    const pId = propertyFilter || undefined;

    Promise.all([listMeetings(pId), listProperties()])
      .then(([m, p]) => {
        let filtered = m;
        if (statusFilter) {
          filtered = m.filter((mt) => mt.status === statusFilter);
        }
        setMeetings(filtered);
        setProperties(p);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setLoadError("Nicht authentifiziert. Bitte erneut anmelden.");
        } else {
          setLoadError(String(err));
        }
      })
      .finally(() => setLoading(false));
  }, [propertyFilter, statusFilter]);

  useEffect(() => {
    reload();
  }, [reload]);

  function setFilter(key: string, value: string) {
    const next = new URLSearchParams(searchParams);
    if (value) {
      next.set(key, value);
    } else {
      next.delete(key);
    }
    setSearchParams(next, { replace: true });
  }

  /** Resolve property name from ID */
  function getPropertyName(propertyId: string): string {
    const prop = properties.find((p) => p.id === propertyId);
    return prop ? prop.name : "—";
  }

  /** Only show WEG/MISCH properties for meeting creation */
  const wegProperties = properties.filter(
    (p) => p.management_type === "WEG" || p.management_type === "MISCH",
  );

  function openCreate() {
    setForm(makeEmptyForm());
    setShowForm(true);
    setError(null);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const created = await createMeeting(form);
      setShowForm(false);
      navigate(`/versammlungen/${created.id}`);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(String(err));
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      <div className={headerRow}>
        <h1>Eigentümerversammlungen</h1>
        <button className="btn btn--primary" onClick={openCreate}>
          + Neue Versammlung
        </button>
      </div>

      {/* Filters */}
      <div className="actions">
        <Select
          aria-label="Objektfilter"
          value={propertyFilter}
          onChange={(e) => setFilter("property_id", e.target.value)}
          className="compact-filter"
        >
          <option value="">Alle Objekte</option>
          {properties.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Versammlungsstatus"
          value={statusFilter}
          onChange={(e) => setFilter("status", e.target.value)}
          className="compact-filter"
        >
          {STATUS_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </Select>
      </div>

      {error && <Notice tone="error">{error}</Notice>}

      {showForm && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Neue Versammlung anlegen</h2>
          <form onSubmit={handleSubmit} className="select-caption-grid form-grid">
            <label>
              WEG-Objekt *
              <Select
                required
                value={form.property_id}
                onChange={(e) =>
                  setForm({ ...form, property_id: e.target.value })
                }
              >
                <option value="">-- Objekt wählen --</option>
                {wegProperties.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Datum *
              <DateField
                required
                value={form.meeting_date}
                onChange={(e) =>
                  setForm({ ...form, meeting_date: e.target.value })
                }
              />
            </label>
            <label>
              Typ *
              <Select
                required
                value={form.meeting_type}
                onChange={(e) =>
                  setForm({ ...form, meeting_type: e.target.value })
                }
              >
                <option value="ORDENTLICH">Ordentlich</option>
                <option value="AUSSERORDENTLICH">Außerordentlich</option>
              </Select>
            </label>
            <label>
              Ort
              <input
                type="text"
                value={form.location ?? ""}
                onChange={(e) =>
                  setForm({ ...form, location: e.target.value })
                }
                placeholder="z. B. Gemeinschaftsraum"
              />
            </label>
            <label className="form-full-width">
              Einladungstext
              <textarea
                rows={3}
                value={form.invitation_text ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    invitation_text: e.target.value || null,
                  })
                }
                placeholder="Optionaler Einladungstext"
              />
            </label>
            <div className="actions form-full-width">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={saving}
              >
                {saving ? "Erstellen…" : "Versammlung anlegen"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => setShowForm(false)}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      <ListState flush loading={loading} error={loadError} retry={reload} empty={null} />
      {!loading && !loadError && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <ListState flush loading={false} error={null} empty={meetings.length === 0 ? "Keine Versammlungen vorhanden." : null} />
          {meetings.length > 0 && <DataTable wide>
              <thead>
                <tr>
                  <th>Datum</th>
                  <th>Objekt</th>
                  <th>Typ</th>
                  <th>Ort</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {meetings.map((m) => (
                  <tr key={m.id}>
                    <td>{formatDate(m.meeting_date)}</td>
                    <td><span className="cell-name">{getPropertyName(m.property_id)}</span></td>
                    <td>
                      {MEETING_TYPE_LABELS[m.meeting_type] ?? m.meeting_type}
                    </td>
                    <td><span className="cell-name">{m.location || "—"}</span></td>
                    <td>
                      <span className={`badge ${STATUS_CSS[m.status] ?? ""}`}>
                        {STATUS_LABELS[m.status] ?? m.status}
                      </span>
                    </td>
                    <td>
                      <Link
                        to={`/versammlungen/${m.id}`} state={listReturnState}
                        className="btn btn--small"
                      >
                        Details
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>}
        </div>
      )}
    </div>
  );
}
