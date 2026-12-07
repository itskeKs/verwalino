import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getWegRun } from "../api/endpoints";

/**
 * „Korrekturentwurf öffnen“ under the refusal. The refusal names the draft only by its id, and a Jahresabrechnung and a
 * Vermögensbericht have their own pages, so the draft is read once to tell which page it opens; without a readable draft there is
 * no link and the refusal text stands alone.
 */
export function CorrectionDraftLink({ draftId }: { draftId: string }) {
  const [path, setPath] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    setPath(null);
    getWegRun(draftId).then(
      (draft) => { if (active) setPath(`${draft.run_type === "VERMOEGENSBERICHT" ? "/vermoegensberichte/" : "/weg-abrechnungen/"}${draft.id}`); },
      () => undefined,
    );
    return () => { active = false; };
  }, [draftId]);
  return path ? <p style={{ margin: "0.5rem 0 0" }}><Link to={path} className="link">Korrekturentwurf öffnen</Link></p> : null;
}
