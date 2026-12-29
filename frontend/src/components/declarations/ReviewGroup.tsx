import type { UnitLabels } from "../../lib/unitLabels";
import { reviewStatusLabels, operationLabels } from "../../lib/domainLabels";
import { candidateView } from "../../lib/candidateDisplay";
import { formatDecimal } from "../../lib/format";
import { useMemo, useState } from "react";
import type { CandidateReviewResult, DeclarationCandidate } from "../../api/types";
import { CandidateDecision, type DecisionLock } from "./CandidateDecision";
import { EvidenceViewer } from "./EvidenceViewer";
import { issuePrefix } from "./issuePrefix";
import { BreakableText } from "../ui/BreakableText";

interface ReviewGroupProps {
  title: string;
  importId: string;
  candidates: DeclarationCandidate[];
  draftRevision: number;
  decisionLock: DecisionLock;
  documentTitles: ReadonlyMap<string, string>;
  labels: UnitLabels;
  onSaved: (result: CandidateReviewResult) => Promise<void> | void;
  onStale: () => Promise<void> | void;
  onBulkAccept: (ids: string[]) => Promise<void> | void;
  bulkPending: boolean;
}

function isSafeForBulk(candidate: DeclarationCandidate): boolean {
  const confidence = Number(candidate.confidence);
  const hasBlockingIssue = candidate.issues.some((issue) => issue.severity === "WARNING" || issue.severity === "BLOCKER" || issue.code.includes("CONFLICT"));
  return candidate.review_status === "PENDING"
    && candidate.operation === "CREATE"
    && candidate.risk_class === "LOW"
    && confidence >= 0.85
    && !candidate.requires_individual_review
    && !hasBlockingIssue
    && !["RULE", "DOCUMENT_RELATION", "MEA_RESCALE"].includes(candidate.candidate_type);
}

function riskText(candidate: DeclarationCandidate): string {
  if (candidate.requires_individual_review) return "Einzelprüfung erforderlich";
  if (candidate.risk_class === "CRITICAL") return "Kritisches Risiko";
  if (candidate.risk_class === "MEDIUM") return "Mittleres Risiko";
  return "Niedriges Risiko";
}

export function ReviewGroup({ title, importId, candidates, draftRevision, decisionLock, documentTitles, labels, onSaved, onStale, onBulkAccept, bulkPending }: ReviewGroupProps) {
  const safeIds = useMemo(() => candidates.filter(isSafeForBulk).map((candidate) => candidate.id), [candidates]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const selectedSafeIds = safeIds.filter((id) => selectedIds.has(id));

  const toggle = (id: string) => setSelectedIds((previous) => {
    const next = new Set(previous);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  return (
    <section className="card grid gap-4" aria-labelledby={`review-group-${title}`}>
      <div className="declaration-review-group-heading [&>*]:!my-0">
        <h2 id={`review-group-${title}`}>{title}</h2>
        {safeIds.length > 0 && (
          <div className="actions">
            <button
              type="button"
              className="btn"
              disabled={bulkPending}
              onClick={() => void onBulkAccept(selectedSafeIds.length > 0 ? selectedSafeIds : safeIds)}
            >
              Sichere Vorschläge akzeptieren ({selectedSafeIds.length || safeIds.length})
            </button>
          </div>
        )}
      </div>
      <div className="declaration-candidate-list !gap-4">
        {candidates.map((candidate) => {
          const selectable = isSafeForBulk(candidate);
          const view = candidateView(candidate, documentTitles, labels.label);
          const openIssues = candidate.issues.filter((issue) => issue.resolution_status === "OPEN");
          return (
            <article className="declaration-candidate grid gap-4 [&>*]:!my-0" key={candidate.id}>
              <header>
                <div>
                  <h3 id={candidate.id} tabIndex={-1}><BreakableText>{view.heading}</BreakableText></h3>
                  <p aria-label={`Prüfstatus: ${reviewStatusLabels[candidate.review_status]}`}><strong>Aktion:</strong> {operationLabels[candidate.operation]} · <strong>Konfidenz:</strong> {formatDecimal(candidate.confidence)} · <strong>Risiko:</strong> {riskText(candidate)} · <strong>Prüfstatus:</strong> {reviewStatusLabels[candidate.review_status]}</p>
                </div>
                {selectable && (
                  <label className="declaration-bulk-select">
                    <input type="checkbox" checked={selectedIds.has(candidate.id)} onChange={() => toggle(candidate.id)} aria-label={`${view.heading} für Sammelfreigabe auswählen`} />
                    Für Sammelfreigabe auswählen
                  </label>
                )}
              </header>
              {view.single ? <div className="declaration-value-grid">
                <section><h4>Alter Wert</h4><p><BreakableText>{view.previous}</BreakableText></p></section>
                <section><h4>Vorschlag</h4><p><BreakableText>{view.proposed}</BreakableText></p></section>
              </div> : <div className="declaration-value-grid">
                <section><h4>Vorschlag</h4>{view.rows.length > 0
                  ? <dl className="declaration-rule-details">{view.rows.map((row, index) => <div key={index}><dt><BreakableText>{row.label}</BreakableText></dt><dd><BreakableText>{row.value}</BreakableText></dd></div>)}</dl>
                  : <p>—</p>}</section>
              </div>}
              <p><strong>Quellen: {candidate.evidence.length}</strong></p>
              {openIssues.length > 0 && <ul className="declaration-issues">{openIssues.map((issue) => <li key={issue.id}>{issuePrefix(issue.severity)}: <BreakableText>{issue.message}</BreakableText></li>)}</ul>}
              <EvidenceViewer importId={importId} evidence={candidate.evidence} documentTitles={documentTitles} />
              <CandidateDecision labels={labels} importId={importId} candidate={candidate} draftRevision={draftRevision} decisionLock={decisionLock} onSaved={onSaved} onStale={onStale} />
            </article>
          );
        })}
      </div>
    </section>
  );
}
