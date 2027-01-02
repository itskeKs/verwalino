import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { DeclarationRunBudget } from "../components/declarations/DeclarationRunBudget";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ApiError, errorMessage } from "../api/client";
import {
  approveDeclarationImport,
  bulkReviewDeclarationCandidates,
  getDeclarationApprovalPreview,
  getDeclarationImport,
  listDeclarationCandidates,
  listDeclarationDocuments,
} from "../api/endpoints";
import type { CandidateIssue, DeclarationImport, ApprovalPreview, DeclarationApprovalRequest, DeclarationCandidate, DeclarationDocument } from "../api/types";
import { useAuth } from "../auth/useAuth";
import { ApprovalSummary } from "../components/declarations/ApprovalSummary";
import type { DecisionLock } from "../components/declarations/CandidateDecision";
import { issuePrefix } from "../components/declarations/issuePrefix";
import { ReviewGroup } from "../components/declarations/ReviewGroup";
import { SourceSecurityNotice } from "../components/SourceSecurityNotice";
import { candidateView, unitNameLookup } from "../lib/candidateDisplay";
import { BreakableText } from "../components/ui/BreakableText";

const GROUPS = [
  ["Stammdaten", "master"],
  ["Einheiten", "units"],
  ["Zuordnungen", "assignments"],
  ["Regeln", "rules"],
  ["Klärungsbedarf", "clarifications"],
] as const;

type GroupKey = typeof GROUPS[number][1];

function groupFor(candidate: DeclarationCandidate): GroupKey {
  if (candidate.candidate_type === "RULE") return "rules";
  if (candidate.issues.some((issue) => issue.resolution_status === "OPEN" && (issue.severity === "WARNING" || issue.severity === "BLOCKER" || issue.code.includes("CONFLICT")))) return "clarifications";
  if (candidate.candidate_type === "ASSIGNMENT" || candidate.candidate_type === "DOCUMENT_RELATION") return "assignments";
  if (candidate.candidate_type === "UNIT_CREATE" || candidate.candidate_type === "UNIT_FIELD" || candidate.candidate_type === "MEA_RESCALE") return "units";
  return "master";
}

function readableError(error: unknown): string {
  return error instanceof Error ? errorMessage(error) : "Die Review-Daten konnten nicht geladen werden.";
}

function focusCandidate(candidateId: string) {
  const heading = document.getElementById(candidateId);
  heading?.scrollIntoView?.({ block: "start" });
  heading?.focus({ preventScroll: true });
}

function ApprovalBlockers({ pendingCount, hints, headings }: {
  pendingCount: number;
  hints: CandidateIssue[];
  headings: ReadonlyMap<string, string>;
}) {
  const pending = pendingCount > 0 ? `Es ${pendingCount === 1 ? "ist noch 1 Vorschlag" : `sind noch ${pendingCount} Vorschläge`} ohne Entscheidung` : null;
  // Only a blocker is a „gesperrter Hinweis“; a rule that needs clarification is a warning, and its line says what it is.
  const blocked = hints.some((issue) => issue.severity === "BLOCKER");
  const lead = pending && blocked ? `${pending} und es gibt gesperrte Hinweise:`
    : pending ? `${pending}.`
    : blocked ? "Es gibt gesperrte Hinweise:"
    : hints.length > 0 ? "" : "Es gibt gesperrte Hinweise.";
  return <>
    <p>Die Freigabe ist noch nicht möglich:{lead && ` ${lead}`}</p>
    {hints.length > 0 && <ul className="declaration-issues">{hints.map((issue) => {
      const id = issue.candidate_id;
      const heading = id && headings.get(id);
      return <li key={issue.id}>
        {id && heading && <>
          <button type="button" className="link-button max-w-full text-left" aria-controls={id}
            onClick={() => focusCandidate(id)}><BreakableText>{heading}</BreakableText></button>:{" "}
        </>}
        <BreakableText>{issue.message}</BreakableText>
      </li>;
    })}</ul>}
  </>;
}

export function DeclarationReviewPage() {
  const { importId } = useParams<{ importId: string }>();

  return <DeclarationReviewImportPage key={importId ?? "missing-import"} importId={importId} />;
}

function DeclarationReviewImportPage({ importId }: { importId: string | undefined }) {
  const { session } = useAuth();
  const navigate = useNavigate();
  const [importDetails, setImportDetails] = useState<DeclarationImport | null>(null);
  const [budgetError, setBudgetError] = useState(false);
  const [candidates, setCandidates] = useState<DeclarationCandidate[]>([]);
  const [documents, setDocuments] = useState<DeclarationDocument[]>([]);
  const [preview, setPreview] = useState<ApprovalPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [bulkPending, setBulkPending] = useState(false);
  const [showConfirmation, setShowConfirmation] = useState(false);
  const [approvalPending, setApprovalPending] = useState(false);
  const [approvalError, setApprovalError] = useState<string | null>(null);
  const reloadGeneration = useRef(0);
  const hasLoaded = useRef(false);
  const openingConfirmation = useRef(false);
  const idempotencyKeyRef = useRef<string | null>(null);
  const approvalInFlight = useRef(false);
  const bulkRequest = useRef<{ fingerprint: string; key: string } | null>(null);
  const bulkInFlight = useRef(false);
  const decisionInFlight = useRef(false);
  const [decisionPending, setDecisionPending] = useState(false);
  const returnFocus = useRef<{ id: string; pointer: boolean } | null>(null);
  const submittedApproval = useRef<DeclarationApprovalRequest | null>(null);
  const [audienceEnabled, setAudienceEnabled] = useState(false);
  const [audienceLabel, setAudienceLabel] = useState("Gebäudedaten");
  const [audienceReason, setAudienceReason] = useState("");
  const [approvalAttempted, setApprovalAttempted] = useState(false);
  const canPrepareAudience = session?.role === "OWNER_ADMIN" && preview?.import_mode === "NEW_PROPERTY";
  const audienceInvalid = audienceEnabled && (!audienceLabel.trim() || !audienceReason.trim());

  const reload = useCallback(async () => {
    if (!importId) return;
    const generation = ++reloadGeneration.current;
    if (!hasLoaded.current) setLoading(true);
    if (generation === reloadGeneration.current) setError(null);
    try {
      const [loadedCandidates, loadedDocuments, loadedPreview] = await Promise.all([
        listDeclarationCandidates(importId),
        listDeclarationDocuments(importId),
        getDeclarationApprovalPreview(importId),
      ]);
      if (generation !== reloadGeneration.current) return;
      setCandidates(loadedCandidates);
      setDocuments(loadedDocuments);
      setPreview(loadedPreview);
      hasLoaded.current = true;
    } catch (caught) {
      if (generation === reloadGeneration.current) setError(readableError(caught));
    } finally {
      if (generation === reloadGeneration.current) setLoading(false);
    }
  }, [importId]);

  useEffect(() => { void reload(); }, [reload]);
  useEffect(() => {
    if (!importId) return;
    let current = true;
    getDeclarationImport(importId).then(value => { if (current) setImportDetails(value); })
      .catch(() => { if (current) setBudgetError(true); });
    return () => { current = false; };
  }, [importId]);

  const documentTitles = useMemo(() => new Map(documents.map((document) => [document.id, document.title])), [documents]);
  // Every open line of the preview, warning or blocker, is a notice once: on the card of its proposal when that card shows it,
  // otherwise under „Hinweise zum Import“, whatever its id looks like and whether the import stored it. A card shows the open
  // notices stored for its proposal, so a line the server only derives (the share total, a refusal of the approval) can name a
  // proposal and still be on no card. „Übernahme“ below is no place for notices: it names again what keeps the approval closed.
  const importHints = useMemo(
    () => (preview?.issues ?? []).filter((line) => line.resolution_status === "OPEN"
      && !candidates.some((candidate) => candidate.id === line.candidate_id && candidate.issues.some(
        (issue) => issue.resolution_status === "OPEN" && issue.code === line.code && issue.severity === line.severity))),
    [candidates, preview],
  );
  // What keeps the approval closed, as far as the preview says: proposals without a decision, the open blocking hints and the rules
  // that need clarification, each by its message. The preview names such a rule with a row of its own while the rule is not rejected
  // or cleared; the warning the reading stored under the same code stays open after that and closes nothing.
  const approvalBlockers = useMemo(
    () => (preview?.issues ?? []).filter((issue) => issue.resolution_status === "OPEN"
      && (issue.severity === "BLOCKER" || issue.id.startsWith("preview-rule-needs-clarification:"))),
    [preview],
  );
  const unitName = useMemo(() => unitNameLookup(candidates), [candidates]);
  const candidateHeadings = useMemo(() => new Map(
    candidates.map(candidate => [candidate.id, candidateView(candidate, documentTitles, unitName).heading]),
  ), [candidates, documentTitles, unitName]);
  const grouped = useMemo(() => {
    const initial: Record<GroupKey, DeclarationCandidate[]> = { master: [], units: [], assignments: [], rules: [], clarifications: [] };
    for (const candidate of candidates) initial[groupFor(candidate)].push(candidate);
    return initial;
  }, [candidates]);

  const handleSaved = useCallback(async () => {
    await reload();
  }, [reload]);

  // Every decision changes the draft revision, so the next one may be sent only once the page has reloaded the revision this one produced.
  const decisionLock = useMemo<DecisionLock>(() => ({
    keepFocus: (id, pointer) => { returnFocus.current = { id, pointer }; },
    takeFocus: id => {
      const kept = returnFocus.current;
      if (kept?.id !== id) return null;
      returnFocus.current = null;
      return kept;
    },
    pending: decisionPending,
    acquire: () => {
      if (decisionInFlight.current) return null;
      decisionInFlight.current = true;
      setDecisionPending(true);
      return () => {
        decisionInFlight.current = false;
        setDecisionPending(false);
      };
    },
  }), [decisionPending]);

  const handleBulkAccept = useCallback(async (ids: string[]) => {
    if (!importId || !preview || ids.length === 0 || bulkPending || bulkInFlight.current) return;
    bulkInFlight.current = true;
    setBulkPending(true);
    setError(null);
    try {
      const body = { draft_revision: preview.draft_revision, candidate_ids: [...ids].sort(), decision: "ACCEPTED" as const };
      const fingerprint = JSON.stringify([importId, body]);
      if (bulkRequest.current?.fingerprint !== fingerprint) {
        bulkRequest.current = { fingerprint, key: globalThis.crypto.randomUUID() };
      }
      await bulkReviewDeclarationCandidates(importId, body, bulkRequest.current.key);
      await reload();
      bulkRequest.current = null;
    } catch (caught) {
      setError(readableError(caught));
    } finally {
      bulkInFlight.current = false;
      setBulkPending(false);
    }
  }, [bulkPending, importId, preview, reload]);

  const openConfirmation = () => {
    if (!preview?.can_approve || showConfirmation || openingConfirmation.current) return;
    openingConfirmation.current = true;
    setApprovalError(null);
    const key = globalThis.crypto.randomUUID();
    idempotencyKeyRef.current = key;
    submittedApproval.current = null;
    setApprovalAttempted(false);
    setShowConfirmation(true);
  };

  const closeConfirmation = () => {
    if (approvalPending) return;
    openingConfirmation.current = false;
    idempotencyKeyRef.current = null;
    submittedApproval.current = null;
    setShowConfirmation(false);
    setApprovalError(null);
  };

  const applyApproval = async () => {
    const key = idempotencyKeyRef.current;
    if (!importId || !preview?.can_approve || !key || approvalPending || approvalInFlight.current || audienceInvalid) return;
    approvalInFlight.current = true;
    setApprovalPending(true);
    setApprovalError(null);
    try {
      const body: DeclarationApprovalRequest = submittedApproval.current ?? {
        draft_revision: preview.draft_revision,
        idempotency_key: key,
        ...(canPrepareAudience && audienceEnabled && session ? {
          new_property_audience: {
            label: audienceLabel.trim(), reason: audienceReason.trim(),
            grants: [{ user_id: session.user_id, capabilities: ["read", "prepare", "approve", "export"], reason: audienceReason.trim() }],
          },
        } : {}),
      };
      submittedApproval.current = body;
      setApprovalAttempted(true);
      const result = await approveDeclarationImport(importId, body);
      openingConfirmation.current = false;
      idempotencyKeyRef.current = null;
      setShowConfirmation(false);
      navigate(`/objekte/${result.property_id}`);
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) await reload();
      setApprovalError(readableError(caught));
    } finally {
      approvalInFlight.current = false;
      setApprovalPending(false);
    }
  };

  if (!importId) return <div className="declaration-review-page grid gap-6 [&>*]:!my-0"><Notice tone="error">Die Import-ID fehlt.</Notice></div>;

  return (
    <div className="declaration-review-page grid gap-6 [&>*]:!my-0">
      <div className="declaration-review-heading">
        <div className="[&>*]:!my-0">
          <h1>Teilungserklärung prüfen</h1>
          <p className="empty-hint">Jede Übernahme bleibt mit ihrer Quelle verbunden. Für risikoreiche Vorschläge ist eine Einzelprüfung erforderlich.</p>
        </div>
        {preview && <span className="badge badge--review">Entwurfsstand {preview.draft_revision}</span>}
      </div>
      {!loading && importHints.length > 0 && (
        <section className="card grid gap-4 [&>*]:!my-0" aria-labelledby="declaration-import-hints-heading">
          <h2 id="declaration-import-hints-heading">Hinweise zum Import</h2>
          <ul className="declaration-issues">{importHints.map((issue) => <li key={issue.id}>{issuePrefix(issue.severity)}: <BreakableText>{issue.message}</BreakableText></li>)}</ul>
        </section>
      )}
      {budgetError && <Notice tone="error">Der Verbrauch konnte nicht geladen werden.</Notice>}
      <DeclarationRunBudget runs={importDetails?.runs ?? []} />
      <ListState flush loading={loading} error={error} retry={() => void reload()}
        empty={candidates.length ? null : "Es liegen keine Vorschläge zur Prüfung vor."} />
      {!loading && preview && (
        <>
          {GROUPS.map(([title, key]) => grouped[key].length > 0 && preview && (
            <ReviewGroup
              key={key}
              title={title}
              importId={importId}
              candidates={grouped[key]}
              draftRevision={preview.draft_revision}
              decisionLock={decisionLock}
              documentTitles={documentTitles}
              unitName={unitName}
              onSaved={handleSaved}
              onStale={reload}
              onBulkAccept={handleBulkAccept}
              bulkPending={bulkPending}
            />
          ))}
          <section className="card grid gap-4 [&>*]:!my-0" aria-labelledby="declaration-approval-heading">
            <h2 id="declaration-approval-heading">Übernahme</h2>
            {!preview.can_approve && <ApprovalBlockers pendingCount={preview.pending_candidate_ids.length} hints={approvalBlockers} headings={candidateHeadings} />}
            <div className="actions"><button type="button" className="btn btn--primary" disabled={!preview?.can_approve} onClick={openConfirmation}>Übernahme vorbereiten</button></div>
          </section>
        </>
      )}
      {showConfirmation && preview && (
        <ApprovalSummary
          preview={preview}
          candidates={candidates}
          documents={documents}
          submitting={approvalPending}
          onConfirm={() => void applyApproval()}
          onClose={closeConfirmation}
          error={approvalError}
          confirmationBlocked={audienceInvalid}
        >
          {canPrepareAudience && <fieldset className="declaration-publication-audience !pt-4 !my-0 !gap-4 [&>*]:!my-0" disabled={approvalPending || approvalAttempted}>
            <legend>Gebäudedatenrechte vorbereiten</legend>
            <p>Die Rechte werden mit der Übernahme gespeichert.</p>
            <SourceSecurityNotice key={session.organization_id} />
            <label><input type="checkbox" checked={audienceEnabled} onChange={(event) => setAudienceEnabled(event.target.checked)} /><span>Für mich Lesen, Bearbeiten, Freigeben und Exportieren vorbereiten</span></label>
            {audienceEnabled && <>
              <div className="declaration-publication-field"><label htmlFor="publication-audience-label">Bezeichnung</label><input id="publication-audience-label" value={audienceLabel} maxLength={255} onChange={(event) => setAudienceLabel(event.target.value)} /></div>
              <div className="declaration-publication-field"><label htmlFor="publication-audience-reason">Begründung</label><textarea id="publication-audience-reason" value={audienceReason} maxLength={2000} onChange={(event) => setAudienceReason(event.target.value)} /></div>
              <p>Weitere Teammitglieder können Sie anschließend unter Gebäudedatenrechte hinzufügen.</p>
            </>}
          </fieldset>}
          {approvalAttempted && approvalError && <p>Ein erneuter Versuch verwendet dieselbe Bestätigung. Für Änderungen brechen Sie ab und öffnen die Übernahme erneut.</p>}
        </ApprovalSummary>
      )}
    </div>
  );
}
