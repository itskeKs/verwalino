import { useConfirm } from "./ui/useConfirm";
import { Notice } from "./ui/notice";
import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ApiError } from '../api/client';
import { deleteWegDraft } from '../api/endpoints';
import type { WegRun } from '../api/types';
import { formatDate } from '../lib/format';

/** The question before a draft goes: a correction draft names its period and says that the statement it corrects stays (#1116). */
function question(run: WegRun): string {
  if (!run.corrected_run_id) return 'Diesen leeren Entwurf endgültig löschen?';
  const period = `${formatDate(run.period_start)} bis ${formatDate(run.period_end)}`;
  return run.run_type === 'VERMOEGENSBERICHT'
    ? `Den Korrekturentwurf des Vermögensberichts ${period} löschen? Der finalisierte Vermögensbericht ${period} bleibt unverändert.`
    : `Den Korrekturentwurf der Abrechnung ${period} löschen? Die finalisierte Abrechnung ${period} bleibt unverändert.`;
}

/** Shared deletion action for the two WEG report families, and the notice that its result leaves on the statement it opens. */
export function WegDraftDelete({ run, disabled = false }: { run: WegRun; disabled?: boolean }) {
  const confirm = useConfirm();
  const navigate = useNavigate();
  const location = useLocation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refused, setRefused] = useState(false);
  // The result of deleting a correction draft arrives with the navigation to the statement it corrected and is not kept in the history entry.
  const [notice] = useState<string | null>(() => run.status === 'draft' ? null : (location.state as { notice?: string } | null)?.notice ?? null);
  const [noticeClosed, setNoticeClosed] = useState(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  useEffect(() => {
    if (notice && location.state) navigate(`${location.pathname}${location.search}`, { replace: true, state: null });
  }, [notice, location, navigate]);
  if (run.status !== 'draft') return notice && !noticeClosed ? <Notice tone="success" confirmation onClose={() => setNoticeClosed(true)}>{notice}</Notice> : null;

  async function remove() {
    if (!await confirm({
      title: question(run),
      description: "Das Löschen kann nicht rückgängig gemacht werden.",
      action: "Löschen bestätigen",
      destructive: true,
    })) return;
    setBusy(true); setError(null);
    try {
      await deleteWegDraft(run.id, run.run_type === 'VERMOEGENSBERICHT');
      if (!active.current) return;
      const base = run.run_type === 'VERMOEGENSBERICHT' ? '/vermoegensberichte' : '/weg-abrechnungen';
      if (run.corrected_run_id) navigate(`${base}/${run.corrected_run_id}`, { state: { notice: 'Der Korrekturentwurf wurde gelöscht.' } });
      else navigate(base);
    } catch (err) {
      if (active.current) {
        setError(err instanceof ApiError ? err.message : 'Der Entwurf konnte nicht gelöscht werden.');
        if (err instanceof ApiError && err.status === 409) setRefused(true);
      }
    } finally {
      if (active.current) setBusy(false);
    }
  }

  return <div className="card grid gap-4 [&>*]:!my-0">
    {run.delete_restriction ? <p>{run.delete_restriction.message}</p>
      : !refused && <div className="actions"><button className="btn btn--danger" disabled={disabled || busy} onClick={remove}>
        {busy ? 'Wird gelöscht…' : 'Entwurf löschen'}
      </button></div>}
    {error && <Notice tone="error">{error}</Notice>}
  </div>;
}
