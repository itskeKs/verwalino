import { importCapacityStatement, type ExceededLimit } from "../lib/importCapacity";

/**
 * The statement that an export cannot be imported on this installation; nothing at all when it can (`limits` is null).
 * `bare` drops the box where the notice already sits inside one (the deletion dialog).
 */
export function ImportCapacityNotice({ limits, bare = false }: { limits: ExceededLimit[] | null; bare?: boolean }) {
  if (!limits) return null;
  return <p role="status" className={bare ? "break-words text-sm" : "break-words rounded-md border border-border bg-secondary/40 p-3 text-sm"}>{importCapacityStatement(limits)}</p>;
}
