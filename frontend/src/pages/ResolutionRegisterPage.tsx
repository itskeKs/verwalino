import { ListState } from "../components/ui/list-state";
import { DataTable } from "../components/ui/table";
import { Notice } from "../components/ui/notice";
import { headerRow } from "../lib/utils";
import { Select } from "../components/ui/select";
/**
 * Resolution register page -- Beschluss-Sammlung (read-only per GoBD/§24 VII).
 *
 * M8: Numbered register entries per WEG property. Only the challenge/revocation
 * annotation (Anfechtungs-/Aufhebungsvermerk) can be edited inline.
 * PDF export for the entire register per property.
 *
 * Register entries are immutable once created -- no deletion, no content edit.
 */

import { useEffect, useState, useCallback } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import {
  listRegisterEntries,
  annotateChallenge,
  registerPdfUrl,
  listProperties,
} from "../api/endpoints";
import type { RegisterEntry, Property } from "../api/types";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { ApiError, errorMessage } from "../api/client";
import { BreakableText } from "../components/ui/BreakableText";

export function ResolutionRegisterPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { hash } = useLocation();
  const [entries, setEntries] = useState<RegisterEntry[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // Inline editing state for challenge annotation
  const [editingEntryId, setEditingEntryId] = useState<string | null>(null);
  const [annotationDraft, setAnnotationDraft] = useState("");
  const [annotationSaving, setAnnotationSaving] = useState(false);
  const [annotationError, setAnnotationError] = useState<string | null>(null);

  const propertyFilter = searchParams.get("property_id") ?? "";

  const reload = useCallback(() => {
    setLoading(true);
    setError(null);

    const propertiesPromise = listProperties();

    if (propertyFilter) {
      Promise.all([listRegisterEntries(propertyFilter), propertiesPromise])
        .then(([e, p]) => {
          setEntries(e);
          setProperties(p);
        })
        .catch((err) => {
          if (err instanceof ApiError && err.status === 401) {
            setError("Nicht authentifiziert. Bitte erneut anmelden.");
          } else {
            setError(errorMessage(err));
          }
        })
        .finally(() => setLoading(false));
    } else {
      propertiesPromise
        .then((p) => {
          setProperties(p);
          setEntries([]);
        })
        .catch((err) => {
          if (err instanceof ApiError && err.status === 401) {
            setError("Nicht authentifiziert. Bitte erneut anmelden.");
          } else {
            setError(errorMessage(err));
          }
        })
        .finally(() => setLoading(false));
    }
  }, [propertyFilter]);

  useEffect(() => {
    reload();
  }, [reload]);

  useEffect(() => {
    if (!loading && hash.startsWith('#beschluss-')) {
      document.getElementById(hash.slice(1))?.scrollIntoView();
    }
  }, [entries, loading, hash]);

  function setFilter(key: string, value: string) {
    const next = new URLSearchParams(searchParams);
    if (value) {
      next.set(key, value);
    } else {
      next.delete(key);
    }
    setSearchParams(next, { replace: true });
  }

  /** Only WEG/MISCH properties have a Beschluss-Sammlung */
  const wegProperties = properties.filter(
    (p) => p.management_type === "WEG" || p.management_type === "MISCH",
  );

  function getPropertyName(propertyId: string): string {
    const prop = properties.find((p) => p.id === propertyId);
    return prop ? prop.name : "—";
  }

  // --- Challenge annotation inline edit ---

  function startAnnotationEdit(entry: RegisterEntry) {
    setEditingEntryId(entry.id);
    setAnnotationDraft(entry.challenge_annotation ?? "");
    setAnnotationError(null);
  }

  async function saveAnnotation() {
    if (!editingEntryId) return;
    setAnnotationSaving(true);
    setAnnotationError(null);
    try {
      const updated = await annotateChallenge(editingEntryId, {
        annotation: annotationDraft || null,
      });
      // Update the entry in the local list
      setEntries((prev) =>
        prev.map((e) => (e.id === updated.id ? updated : e)),
      );
      setEditingEntryId(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setAnnotationError(
          "Fehler: Dieser Eintrag kann nicht mehr geändert werden.",
        );
      } else {
        setAnnotationError(errorMessage(err));
      }
    } finally {
      setAnnotationSaving(false);
    }
  }

  function handleDownloadPdf() {
    if (!propertyFilter) return;
    window.open(registerPdfUrl(propertyFilter), "_blank");
  }

  return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      <div className={headerRow}>
        <h1>Beschluss-Sammlung</h1>
        {propertyFilter && entries.length > 0 && (
          <button className="btn btn--primary" onClick={handleDownloadPdf}>
            Beschluss-Sammlung PDF
          </button>
        )}
      </div>

      {/* Property filter */}
      <div className="actions">
        <Select
          aria-label="Objektfilter"
          value={propertyFilter}
          onChange={(e) => setFilter("property_id", e.target.value)}
          className="compact-filter"
        >
          <option value="">WEG-Objekt wählen</option>
          {wegProperties.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
      </div>

      {/* GoBD/§24 VII notice */}
      <Notice tone="warning">
        <strong>Hinweis (§ 24 Abs. 7 WEG):</strong> Die Beschluss-Sammlung ist
        unveränderbar. Einträge können nicht gelöscht oder inhaltlich
        geändert werden. Nur ein Anfechtungs- oder Aufhebungsvermerk kann
        nachgetragen werden.
      </Notice>

      {annotationError && (
        <Notice tone="error">
          <strong>Fehler:</strong> {annotationError}
        </Notice>
      )}

      <ListState flush loading={loading} error={error} retry={reload}
        empty={!propertyFilter ? "Bitte wählen Sie ein WEG-Objekt, um dessen Beschluss-Sammlung anzuzeigen." : null} />
      {propertyFilter && !loading && !error && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>
            Beschluss-Sammlung: <BreakableText>{getPropertyName(propertyFilter)}</BreakableText>
          </h2>
          <ListState flush loading={false} error={null} empty={entries.length === 0 ? "Keine Einträge in der Beschluss-Sammlung vorhanden." : null} />
          {entries.length > 0 && <DataTable wide>
              <thead>
                <tr>
                  <th>Nr.</th>
                  <th>Datum der Versammlung</th>
                  <th>Eingetragen am</th>
                  <th>Ort</th>
                  <th>Beschlusswortlaut</th>
                  <th>
                    Anfechtungs-/Aufhebungsvermerk
                  </th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => (
                  <tr key={entry.id} id={`beschluss-${entry.id}`}>
                    <td>
                      {entry.sequence_number}
                    </td>
                    <td>{formatDate(entry.resolution_date)}</td>
                    <td>{formatDate(entry.entry_date)}</td>
                    <td><BreakableText>{entry.location || "—"}</BreakableText></td>
                    <td>
                      <div className="whitespace-pre-wrap"><BreakableText>{entry.wording}</BreakableText></div>
                      {(entry.special_levies ?? []).map(levy => <p key={levy.id}><Link to={`/sonderumlagen?property_id=${encodeURIComponent(entry.property_id)}&accounting_scope_id=${encodeURIComponent(levy.accounting_scope_id)}#sonderumlage-${levy.id}`}><span>Sonderumlage <span className="amount">{formatMoney(centsFromDecimal(levy.amount))}</span>, fällig {formatDate(levy.due_date)}</span></Link></p>)}
                    </td>
                    <td>
                      {editingEntryId === entry.id ? (
                        <div className="grid gap-2 [&>*]:!my-0">
                          <textarea
                            rows={3}
                            value={annotationDraft}
                            onChange={(e) =>
                              setAnnotationDraft(e.target.value)
                            }
                            placeholder="Vermerk eingeben oder leer lassen zum Entfernen"
                          />
                          <div className="actions">
                            <button
                              className="btn btn--small btn--primary"
                              onClick={saveAnnotation}
                              disabled={annotationSaving}
                            >
                              {annotationSaving
                                ? "…"
                                : "Speichern"}
                            </button>
                            <button
                              className="btn btn--small"
                              onClick={() => setEditingEntryId(null)}
                            >
                              Abbrechen
                            </button>
                          </div>
                        </div>
                      ) : (
                        <div className="grid gap-2 [&>*]:!my-0">
                          {entry.challenge_annotation ? (
                            <span className="text-sm font-medium text-destructive">
                              <BreakableText>{entry.challenge_annotation}</BreakableText>
                            </span>
                          ) : (
                            <span className="text-sm text-muted-foreground italic">
                              Kein Vermerk
                            </span>
                          )}
                          <button
                            className="btn btn--small justify-self-start"
                            onClick={() => startAnnotationEdit(entry)}
                          >
                            {entry.challenge_annotation
                              ? "Vermerk bearbeiten"
                              : "Vermerk hinzufügen"}
                          </button>
                        </div>
                      )}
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
