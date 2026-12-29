import { mapUnitReference } from "../../lib/candidateDisplay";
import { hasUnitSuffix } from "../../lib/ruleDisplay";
import { Notice } from "../ui/notice";
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { reviewDeclarationCandidate } from "../../api/endpoints";
import type { CandidateReviewResult, DeclarationCandidate, NonNullJsonValue } from "../../api/types";

/** One decision at a time for the whole review page: `acquire` is refused (null) while a decision or the reload after it runs. */
export interface DecisionLock {
  pending: boolean;
  acquire: () => (() => void) | null;
  /** Keeps the proposal whose decision is running and how it was pressed: its card takes the focus back, also where the reload
   *  moved it to another group. */
  keepFocus: (id: string, pointer: boolean) => void;
  /** The kept press of this proposal, once; null for every other proposal. */
  takeFocus: (id: string) => { pointer: boolean } | null;
}

interface CandidateDecisionProps {
  importId: string;
  candidate: DeclarationCandidate;
  unitName: (key: string) => string;
  draftRevision: number;
  decisionLock: DecisionLock;
  onSaved: (result: CandidateReviewResult) => Promise<void> | void;
  onStale: () => Promise<void> | void;
}

// Use the same field selection for the JSON editor and the submitted correction.
function unitReferences(convert: (key: string) => string) {
  return (field: string, value: unknown) => {
    if (field === "unit_subject_keys" && Array.isArray(value)) {
      return value.map(key => typeof key === "string" ? convert(key) : key);
    }
    if (field === "unit_subject_key") return mapUnitReference(value, convert);
    return value;
  };
}

function correctionEditor(candidate: DeclarationCandidate, unitName: (key: string) => string) {
  const keys = new Map<string, string>();
  const labels = new Map<string, string>();
  const display = unitReferences(key => {
    if (!hasUnitSuffix(key)) return key;
    const existing = labels.get(key);
    if (existing) return existing;
    const name = unitName(key);
    let label = name;
    for (let index = 2; keys.has(label); index++) label = `${name} (${index})`;
    keys.set(label, key);
    labels.set(key, label);
    return label;
  });
  const initial = JSON.stringify(candidate.corrected_value_json ?? candidate.proposed_value_json ?? {}, display, 2);
  return { initial, restore: unitReferences(label => keys.get(label) ?? label) };
}

function matchesRecordedValue(text: string, restore: ReturnType<typeof unitReferences>, candidate: DeclarationCandidate): boolean {
  try {
    return JSON.stringify(JSON.parse(text, restore)) === JSON.stringify(candidate.corrected_value_json ?? candidate.proposed_value_json ?? {});
  } catch {
    return false;
  }
}

function riskText(candidate: DeclarationCandidate): string {
  if (candidate.requires_individual_review) return "Einzelprüfung erforderlich";
  if (candidate.risk_class === "CRITICAL") return "Kritisches Risiko";
  if (candidate.risk_class === "MEDIUM") return "Mittleres Risiko";
  return "Niedriges Risiko";
}

export function CandidateDecision({ importId, candidate, unitName, draftRevision, decisionLock, onSaved, onStale }: CandidateDecisionProps) {
  // Keep the draft and its reference mapping together across stale reloads.
  const [editor] = useState(() => correctionEditor(candidate, unitName));
  const [correction, setCorrection] = useState(editor.initial);
  const [comment, setComment] = useState(candidate.review_comment ?? "");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A refusal that belongs to the comment field: it shows at the field, which takes the focus once the card accepts input again.
  const [commentError, setCommentError] = useState<string | null>(null);
  const commentField = useRef<HTMLTextAreaElement>(null);
  const reviewRequest = useRef<{ fingerprint: string; key: string } | null>(null);
  const legend = useRef<HTMLLegendElement>(null);
  const byPointer = useRef(false);
  useEffect(() => {
    if (commentError && !pending) commentField.current?.focus();
  }, [commentError, pending]);
  // The decided button turns disabled and the browser drops the focus to the body: it comes back to this decision.
  useEffect(() => {
    if (decisionLock.pending) return;
    const returning = decisionLock.takeFocus(candidate.id);
    if (!returning) return;
    if (document.activeElement !== document.body || !legend.current) return;
    // The browser shows the ring on a focus it did not get from a click; after a press with the pointer the mark leaves it out.
    legend.current.toggleAttribute("data-pointer", returning.pointer);
    legend.current.focus({ preventScroll: true });
  }, [decisionLock, candidate.id]);

  // The decision on record stays as it is until the comment (or, for a correction, the corrected value) changes.
  const unchanged = comment.trim() === (candidate.review_comment ?? "").trim();
  const recorded = (decision: DeclarationCandidate["review_status"]) => candidate.review_status === decision && unchanged
    && (decision !== "CORRECTED" || matchesRecordedValue(correction, editor.restore, candidate));

  const submit = async (decision: "ACCEPTED" | "CORRECTED" | "REJECTED" | "NEEDS_CLARIFICATION") => {
    setError(null);
    setCommentError(null);
    let correctedValue: NonNullJsonValue | undefined;
    if (decision === "CORRECTED") {
      try {
        const parsed: unknown = JSON.parse(correction, editor.restore);
        if (parsed === null || typeof parsed === "undefined") throw new Error();
        correctedValue = parsed as NonNullJsonValue;
      } catch {
        setError("Der korrigierte Wert muss gültiges JSON sein.");
        return;
      }
    }
    if (decision === "NEEDS_CLARIFICATION" && !comment.trim()) {
      setCommentError("Bitte begründen Sie den Klärungsbedarf.");
      return;
    }

    const release = decisionLock.acquire();
    if (!release) return;
    decisionLock.keepFocus(candidate.id, byPointer.current);
    setPending(true);
    try {
      const body = decision === "CORRECTED"
        ? { draft_revision: draftRevision, decision, corrected_value: correctedValue!, ...(comment.trim() ? { comment: comment.trim() } : {}) }
        : decision === "NEEDS_CLARIFICATION"
          ? { draft_revision: draftRevision, decision, comment: comment.trim() }
          : { draft_revision: draftRevision, decision, ...(comment.trim() ? { comment: comment.trim() } : {}) };
      const fingerprint = JSON.stringify([importId, candidate.id, body]);
      if (reviewRequest.current?.fingerprint !== fingerprint) {
        reviewRequest.current = { fingerprint, key: globalThis.crypto.randomUUID() };
      }
      const result = await reviewDeclarationCandidate(importId, candidate.id, body, reviewRequest.current.key);
      await onSaved(result);
      reviewRequest.current = null;
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setError("Der Entwurf wurde parallel geändert. Aktuelle Daten wurden neu geladen; Ihre Korrektur bleibt erhalten.");
        await onStale();
      } else if (caught instanceof ApiError && caught.status === 422 && caught.code === "COMMENT_REQUIRED") {
        setCommentError(decision === "REJECTED" ? "Bitte begründen Sie die Ablehnung im Kommentarfeld." : "Bitte begründen Sie den Klärungsbedarf.");
      } else {
        setError(caught instanceof Error ? errorMessage(caught) : "Die Entscheidung konnte nicht gespeichert werden.");
      }
    } finally {
      setPending(false);
      release();
    }
  };

  return (
    <fieldset className="candidate-decision !pt-4 !gap-4 [&>*]:!my-0" disabled={pending}
      onPointerDown={() => { byPointer.current = true; }} onKeyDown={() => { byPointer.current = false; }}>
      <legend ref={legend} tabIndex={-1} className="data-[pointer]:!outline-0" onBlur={(event) => event.currentTarget.removeAttribute("data-pointer")}>Entscheidung</legend>
      <p><strong>Risiko:</strong> {riskText(candidate)}</p>
      {candidate.requires_individual_review && <p>Dieser Vorschlag kann nicht gesammelt freigegeben werden.</p>}
      <div className="grid gap-[6px] [&>label]:!my-0"><label htmlFor={`candidate-correction-${candidate.id}`}>Korrigierter JSON-Wert</label>
      <textarea
        id={`candidate-correction-${candidate.id}`}
        value={correction}
        onChange={(event) => setCorrection(event.target.value)}
        rows={4}
        aria-describedby={`candidate-correction-help-${candidate.id}`}
      /></div>
      <p id={`candidate-correction-help-${candidate.id}`} className="empty-hint empty-hint--flush">Strukturierte Werte wie MEA und Formeln werden als JSON gespeichert.</p>
      <div className="grid gap-[6px] [&>label]:!my-0" data-field-error={commentError ?? undefined}><label htmlFor={`candidate-comment-${candidate.id}`}>Kommentar</label>
      <textarea id={`candidate-comment-${candidate.id}`} ref={commentField} value={comment} rows={2}
        data-refusal={commentError ?? undefined} aria-invalid={commentError ? true : undefined}
        onChange={(event) => { setComment(event.target.value); setCommentError(null); }} />
      {commentError && <span role="alert" className="sr-only">{commentError}</span>}</div>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="actions declaration-decision-actions">
        <button type="button" className="btn btn--primary" disabled={decisionLock.pending || recorded("ACCEPTED")} onClick={() => void submit("ACCEPTED")}>Akzeptieren</button>
        <button type="button" className="btn" disabled={decisionLock.pending || recorded("CORRECTED")} onClick={() => void submit("CORRECTED")}>Korrektur speichern</button>
        <button type="button" className="btn" disabled={decisionLock.pending || recorded("NEEDS_CLARIFICATION")} onClick={() => void submit("NEEDS_CLARIFICATION")}>Klärung anfordern</button>
        <button type="button" className="btn btn--danger" disabled={decisionLock.pending || recorded("REJECTED")} onClick={() => void submit("REJECTED")}>Ablehnen</button>
      </div>
    </fieldset>
  );
}
