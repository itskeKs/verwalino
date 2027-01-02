import "./BreakableText.css";

/** Tokens longer than this many characters may break anywhere; shorter ones never break inside. */
export const BREAKABLE_TOKEN_LENGTH = 30;

const LONG_TOKEN = new RegExp(`(\\S{${BREAKABLE_TOKEN_LENGTH + 1},})`);

/** Free text for table cells and rows: an ordinary word stays whole, an unbreakable string
 *  (an 80-character reference, a file name, a pasted ID) may break after any character, so it
 *  wraps inside its column instead of widening the table. The string stays one text node: an element
 *  between its characters (`<wbr>`) makes assistive technology spell it out. */
export function BreakableText({ children }: { children: string }) {
  // The long tokens stand at the odd places.
  return <>{children.split(LONG_TOKEN).map((part, index) => index % 2 ? <span key={index} className="breakable-token">{part}</span> : part)}</>;
}
