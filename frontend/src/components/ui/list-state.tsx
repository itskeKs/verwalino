import type { ReactNode } from "react";
import { Notice } from "./notice";

interface Props {
  loading: boolean;
  error: string | null;
  // A page that has its own reload control beside the list leaves it out: two buttons for one action are noise.
  retry?: () => void;
  empty: string | null;
  action?: ReactNode;
  // The container owns the gap to its neighbours (`grid gap-4`): the hint then carries no padding of its own.
  flush?: boolean;
}

export function ListState({ loading, error, retry, empty, action, flush }: Props) {
  if (loading) return <p role="status">Wird geladen …</p>;
  if (error) return <Notice tone="error">
    <p>{error}</p>
    {retry && <button type="button" className="btn mt-2" onClick={retry}>Erneut laden</button>}
  </Notice>;
  return empty ? <><p className={flush ? "empty-hint empty-hint--flush" : "empty-hint"}>{empty}</p>{action}</> : null;
}
