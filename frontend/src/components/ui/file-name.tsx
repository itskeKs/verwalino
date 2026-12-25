import { splitFileName } from "../../lib/fileName";
import "./file-name.css";

/**
 * A file name in a heading, a cell or a sentence. It breaks like any long token (the box decides how: `.cell-name`, `break-words`),
 * but never inside its end. One helper for every place that shows a file name (DESIGN.md "Costs, receipts and inbox review").
 */
export function FileName({ name }: { name: string }) {
  const { head, tail } = splitFileName(name);
  return <>{head}{tail && <span className="file-name-tail">{tail}</span>}</>;
}
