import { splitFileName } from "../../lib/fileName";
import { BreakableText } from "./BreakableText";
import "./file-name.css";

/**
 * A file name in a heading, a cell or a sentence. Its beginning goes through `BreakableText` like any free text (a long name breaks
 * after any character, a short word stays whole), its end never breaks, and a heading does not hyphenate it. One helper for every place that shows a file name (DESIGN.md "Costs, receipts and inbox review").
 */
export function FileName({ name }: { name: string }) {
  const { head, tail } = splitFileName(name);
  return <span className="file-name"><BreakableText>{head}</BreakableText>{tail && <span className="file-name-tail">{tail}</span>}</span>;
}
