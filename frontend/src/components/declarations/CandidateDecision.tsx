import { mapUnitReference } from "../../lib/candidateDisplay";
import { normalizeLabel, type UnitLabels } from "../../lib/unitLabels";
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
  labels: UnitLabels;
  draftRevision: number;
  decisionLock: DecisionLock;
  onSaved: (result: CandidateReviewResult) => Promise<void> | void;
  onStale: () => Promise<void> | void;
}

class UnitReferenceError extends Error {}

// Keep the original value alongside each free-text field. A literal can look exactly like a displayed reference.
function unitReferences(value: unknown, convert: (key: string) => string, free: (text: string) => string, original?: unknown): unknown {
  function visit(item: unknown, field: string, before: unknown): unknown {
    if (field === "unit_subject_key") return mapUnitReference(item, convert);
    if (Array.isArray(item)) return item.map((entry, i) => visit(entry, field, Array.isArray(before) ? before[i] : undefined));
    if (item && typeof item === "object") {
      const previous = before && typeof before === "object" ? before as Record<string, unknown> : {};
      return Object.fromEntries(Object.entries(item).map(([key, entry]) => [key, visit(entry, key, previous[key])]));
    }
    if (typeof item !== "string") return item;
    if (field === "unit_subject_keys") return convert(item);
    if (["additional_scope", "applies_to", "subject_key", "responsibility"].includes(field) && item !== before) return free(item);
    return item;
  }
  return visit(value, "", original);
}

function correctionEditor(value: unknown, units: UnitLabels) {
  const unresolved = new Map<string, string>();
  const freeText = new Map<string, string>();
  const references = new Set<string>();
  function display(key: string) {
    references.add(key);
    const label = units.label(key);
    if (!units.has(key)) unresolved.set(normalizeLabel(label), key);
    return label;
  }
  const initial = JSON.stringify(unitReferences(value, display, text => {
    if (!text.startsWith("unit:")) return text;
    const label = `Einheit ${display(text)}`;
    freeText.set(label, text);
    return label;
  }), null, 2);
  const restore = (input: unknown) => unitReferences(input, text => {
    const normalized = normalizeLabel(text);
    const key = units.byLabel.get(normalized) ?? unresolved.get(normalized);
    if (key) return key;
    if (units.has(text)) return text;
    const choices = units.choices(text);
    throw new UnitReferenceError(choices.length
      ? `Die Einheit „${text}“ ist nicht eindeutig. In Frage kommen: ${choices.join(", ")}.`
      : `Die Einheit „${text}“ gibt es in diesem Import nicht. Bitte verwenden Sie die Bezeichnung aus der Überschrift einer Einheit.`);
  }, text => freeText.get(text) ?? text, value);

  const ambiguous = [...references].filter(key => units.suggestions(key).length);
  const help = ambiguous.length
    ? ambiguous.map(key => `Für „${units.label(key)}“ kommen in Frage: ${units.suggestions(key).join(", ")}.`).join(" ")
    : references.size && units.example ? `Einheiten stehen hier mit der Bezeichnung aus ihrer Überschrift, zum Beispiel „${units.example}“.` : "";
  return { initial, restore, help, signature: units.signature };
}

function relabel(text: string, editor: ReturnType<typeof correctionEditor>, units: UnitLabels) {
  if (editor.signature !== units.signature) {
    try {
      const current = correctionEditor(editor.restore(JSON.parse(text)), units);
      return { correction: current.initial, editor: current };
    } catch {
      // Keep the old vocabulary until an incomplete edit can be resolved.
    }
  }
  return { correction: text, editor };
}

function matchesRecordedValue(text: string, restore: (input: unknown) => unknown, candidate: DeclarationCandidate): boolean {
  try {
    return JSON.stringify(restore(JSON.parse(text))) === JSON.stringify(candidate.corrected_value_json ?? candidate.proposed_value_json ?? {});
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

export function CandidateDecision({ importId, candidate, labels, draftRevision, decisionLock, onSaved, onStale }: CandidateDecisionProps) {
  // Keep the draft and its reference mapping together across stale reloads.
  const [draft, setDraft] = useState(() => {
    const editor = correctionEditor(candidate.corrected_value_json ?? candidate.proposed_value_json ?? {}, labels);
    return { editor, correction: editor.initial };
  });
  const { editor, correction } = draft;
  if (editor.signature !== labels.signature) {
    const updated = relabel(correction, editor, labels);
    if (updated.editor !== editor) setDraft(updated);
  }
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
        const parsed: unknown = editor.restore(JSON.parse(correction));
        if (parsed === null || typeof parsed === "undefined") throw new Error();
        correctedValue = parsed as NonNullJsonValue;
      } catch (error) {
        setError(error instanceof UnitReferenceError ? error.message : "Der korrigierte Wert muss gültiges JSON sein.");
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
        onChange={(event) => setDraft(relabel(event.target.value, editor, labels))}
        rows={4}
        aria-describedby={`candidate-correction-help-${candidate.id}`}
      /></div>
      <p id={`candidate-correction-help-${candidate.id}`} className="empty-hint empty-hint--flush">Strukturierte Werte wie MEA und Formeln werden als JSON gespeichert.{editor.help && <span className="block [overflow-wrap:anywhere]">{editor.help}</span>}</p>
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
