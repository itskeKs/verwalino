import type { ReactNode } from "react";
import { Notice } from "./notice";

interface Props {
  loading: boolean;
  error: string | null;
  retry: () => void;
  empty: string | null;
  action?: ReactNode;
}

export function ListState({ loading, error, retry, empty, action }: Props) {
  if (loading) return <p role="status">Wird geladen …</p>;
  if (error) return <Notice tone="error">
    <p>{error}</p>
    <button type="button" className="btn mt-2" onClick={retry}>Erneut laden</button>
  </Notice>;
  return empty ? <><p className="empty-hint">{empty}</p>{action}</> : null;
}
