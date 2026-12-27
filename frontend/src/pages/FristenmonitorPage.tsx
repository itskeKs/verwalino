import { headerRow } from "../lib/utils";
import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { ListState } from "../components/ui/list-state";
import { DateField } from "../components/ui/date-field";
/**
 * Fristenmonitor (M9) -- read-only overview of statutory and provisional
 * deadlines: §556 III BK deadline (hard), WEG/Wirtschaftsplan deadlines
 * (provisional [§18]), overdue open items (overdue from one item on) + Beleg retention (informational).
 *
 * Sorted by urgency by the backend (OVERDUE -> DUE -> UPCOMING -> INFO -> OK).
 */

import { useEffect, useState } from "react";
import { formatDate } from "../lib/format";
import { listFristen } from "../api/endpoints";
import type { DeadlineItem, DeadlineStatus } from "../api/types";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { ApiError, errorMessage } from "../api/client";
import { Card, CardContent } from "../components/ui/card";
import { Badge, type BadgeTone } from "../components/ui/badge";

const KIND_LABELS: Record<string, string> = {
  BK_ABRECHNUNG: "Betriebskostenabrechnung",
  WEG_JAHRESABRECHNUNG: "WEG-Jahresabrechnung",
  WEG_VERMOEGENSBERICHT: "Vermögensbericht",
  WIRTSCHAFTSPLAN: "Wirtschaftsplan",
  OFFENE_POSTEN: "Überfällige offene Posten",
  BELEG_AUFBEWAHRUNG: "Beleg-Aufbewahrung",
};

const STATUS_META: Record<DeadlineStatus, { label: string; tone: BadgeTone }> = {
  OVERDUE: { label: "Überfällig", tone: "destructive" },
  DUE: { label: "Fällig", tone: "warning" },
  UPCOMING: { label: "Anstehend", tone: "primary" },
  INFO: { label: "Info", tone: "info" },
  OK: { label: "Erledigt", tone: "success" },
};

function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

/** Make backend detail text reader-friendly, texts stored with "section" included: "section 556 III BGB" -> "§ 556 Abs. 3 BGB". */
function prettyDetail(detail: string): string {
  return detail.replaceAll("section ", "§ ").replaceAll("§ 556 III ", "§ 556 Abs. 3 ");
}

export function FristenmonitorPage() {
  const [attempt, setAttempt] = useState(0);
  const [referenceDate, setReferenceDate] = useState<string>(todayIso());
  const [scopeId, setScopeId] = useState<string | null>(null);
  const [result, setResult] = useState<{
    referenceDate: string;
    scopeId: string | null;
    items: DeadlineItem[];
    error: string | null;
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    listFristen(referenceDate, scopeId || undefined)
      .then(items => {
        if (!cancelled) setResult({ referenceDate, scopeId, items, error: null });
      })
      .catch(err => {
        if (cancelled) return;
        const error = err instanceof ApiError && err.status === 401
          ? "Nicht authentifiziert. Bitte erneut anmelden."
          : errorMessage(err);
        setResult({ referenceDate, scopeId, items: [], error });
      });
    return () => { cancelled = true; };
  }, [referenceDate, scopeId, attempt]);

  const loading = result?.referenceDate !== referenceDate || result?.scopeId !== scopeId;
  const error = loading ? null : result?.error;
  const items = !loading && !error ? result?.items ?? [] : [];
  const available = !loading && !error;

  const actionCount = items.filter(
    (i) => i.status === "OVERDUE" || i.status === "DUE",
  ).length;

  return (
    <div className="grid gap-6 [&>*]:!my-0">
      <div className={headerRow}>
        <h1>Fristenmonitor</h1>
        <label className="select-caption-stack">
          Stichtag
          <DateField
            value={referenceDate}
            onChange={(e) => { const date = e.target.value || todayIso(); if (date !== referenceDate) { setResult(null); setReferenceDate(date); } }}
          />
        </label>
      </div>

      <div className="form-grid max-w-xl">
        <div className="form-full-width"><AccountingScopeSelector capability="read" value={scopeId} onChange={id => { if (id !== scopeId) { setResult(null); setScopeId(id); } }} /></div>
      </div>
      <p className="text-sm text-muted-foreground">
        {loading ? "Fristen werden geladen." : error ? "Fristenübersicht nicht verfügbar." : actionCount > 0
          ? actionCount === 1 ? "Eine Frist erfordert Aufmerksamkeit." : `${actionCount} Fristen erfordern Aufmerksamkeit.`
          : "Keine überfälligen oder fälligen Fristen zum Stichtag."}{" "}
        Die BK-Frist (§ 556 Abs. 3 BGB) ist gesetzlich; WEG-/Wirtschaftsplan-Fristen
        sind provisorisch und müssen fachlich bestätigt werden.
      </p>

      <Card><CardContent>
        <ListState loading={loading} error={error ?? null} retry={() => { setResult(null); setAttempt(value => value + 1); }}
          empty={!items.length ? "Keine Fristen vorhanden." : null} />
        {items.length > 0 && (
          <DataTable wide>
            <thead>
              <tr>
                <th>Status</th>
                <th>Art</th>
                <th>Bezug</th>
                <th>Fällig am</th>
                <th>Hinweis</th>
              </tr>
            </thead>
            <tbody>
              {items.map((it, idx) => (
                <tr key={`${it.kind}-${it.reference}-${idx}`}>
                  <td>
                    <Badge tone={STATUS_META[it.status].tone}>
                      {STATUS_META[it.status].label}
                    </Badge>
                  </td>
                  <td>
                    <div className="grid gap-2"><span className="font-medium">
                      {KIND_LABELS[it.kind] ?? "Sonstige Frist"}
                    </span>
                    {/* Without a badge there is no badge row: its gap would lift the text out of the line of the other cells. */}
                    {(it.is_statutory || it.is_provisional) && <div className="flex flex-wrap gap-2">
                      {it.is_statutory && <Badge tone="primary">gesetzlich</Badge>}
                      {it.is_provisional && (
                        <Badge tone="info">provisorisch</Badge>
                      )}
                    </div>}</div>
                  </td>
                  <td><BreakableText>{it.reference}</BreakableText></td>
                  <td>
                    {it.due_date ? formatDate(it.due_date) : "—"}
                  </td>
                  <td>
                    <BreakableText>{prettyDetail(it.detail)}</BreakableText>
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
      </CardContent></Card>

      {available && actionCount === 0 && items.length > 0 && (
        <Notice tone="success">Alle fälligen Fristen sind erledigt.</Notice>
      )}
    </div>
  );
}
