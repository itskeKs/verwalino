import { importCapacityStatement, type ExceededLimit } from "../lib/importCapacity";
import { Notice } from "./ui/notice";

/**
 * The statement that an export cannot be imported on this installation; nothing at all when it can (`limits` is null).
 * `bare` drops the box where the notice already sits inside one (the deletion dialog).
 */
export function ImportCapacityNotice({ limits, bare = false }: { limits: ExceededLimit[] | null; bare?: boolean }) {
  if (!limits) return null;
  return bare ? <p role="status">{importCapacityStatement(limits)}</p> : <Notice tone="warning">{importCapacityStatement(limits)}</Notice>;
}
