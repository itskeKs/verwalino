import { Notice } from "../ui/notice";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogFooter } from "../ui/dialog";
import { type ReactNode } from "react";
import type { ApprovalPreview, DeclarationCandidate, DeclarationDocument } from "../../api/types";
import { issuePrefix } from "./issuePrefix";
import { BreakableText } from "../ui/BreakableText";

interface ApprovalSummaryProps {
  preview: ApprovalPreview;
  candidates: DeclarationCandidate[];
  documents: DeclarationDocument[];
  submitting: boolean;
  onConfirm: () => void;
  onClose: () => void;
  error: string | null;
  children?: ReactNode;
  confirmationBlocked?: boolean;
}

export function ApprovalSummary({ preview, candidates, documents, submitting, onConfirm, onClose, error, children, confirmationBlocked }: ApprovalSummaryProps) {
  const effective = candidates.filter((candidate) => candidate.review_status === "ACCEPTED" || candidate.review_status === "CORRECTED");
  const creates = effective.filter((candidate) => candidate.operation === "CREATE").length;
  const updates = effective.filter((candidate) => candidate.operation === "UPDATE").length;
  const unchanged = effective.filter((candidate) => candidate.operation === "KEEP").length;
  const rejected = candidates.filter((candidate) => candidate.review_status === "REJECTED").length;
  const meaEffects = effective.filter((candidate) => candidate.candidate_type === "MEA_RESCALE").length;
  const unresolved = preview.pending_candidate_ids.length + preview.issues.filter((issue) => issue.severity === "BLOCKER" || issue.resolution_status !== "RESOLVED").length;

  return (
    <Dialog open onOpenChange={open => { if (!open && !submitting) onClose(); }}>
      <DialogContent aria-modal="true">
      <DialogTitle>Übernahme bestätigen</DialogTitle>
      <DialogDescription>Die Übernahme schreibt erst nach dieser Bestätigung in die kanonischen Objekt-Daten.</DialogDescription>
      <dl className="declaration-approval-summary !my-0">
        <div><dt>Neue Einträge</dt><dd>{creates}</dd></div>
        <div><dt>Aktualisierungen</dt><dd>{updates}</dd></div>
        <div><dt>Unveränderte Werte</dt><dd>{unchanged}</dd></div>
        <div><dt>Abgelehnte Vorschläge</dt><dd>{rejected}</dd></div>
        <div><dt>Offene Punkte</dt><dd>{unresolved}</dd></div>
        <div><dt>Dokumente</dt><dd>{documents.length}</dd></div>
        <div><dt>MEA-Skalierungseffekte</dt><dd>{meaEffects}</dd></div>
      </dl>
      {preview.issues.length > 0 && <ul className="declaration-issues">{preview.issues.map((issue) => <li key={issue.id}>{issuePrefix(issue.severity)}: <BreakableText>{issue.message}</BreakableText></li>)}</ul>}
      {children}
      {error && <Notice tone="error">{error}</Notice>}
      <DialogFooter>
        <button type="button" className="btn btn--primary" disabled={submitting || !preview.can_approve || confirmationBlocked} onClick={onConfirm}>Endgültig übernehmen</button>
        <button type="button" className="btn" disabled={submitting} onClick={onClose}>Abbrechen</button>
      </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
