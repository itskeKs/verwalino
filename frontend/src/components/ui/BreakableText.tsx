import { Fragment } from "react";

/** Tokens longer than this many characters may break anywhere; shorter ones never break inside. */
export const BREAKABLE_TOKEN_LENGTH = 30;

/** Free text for table cells and rows: an ordinary word stays whole, an unbreakable string
 *  (an 80-character reference, a file name, a pasted ID) gets a break opportunity after every
 *  character, so it wraps inside its column instead of widening the table. */
export function BreakableText({ children }: { children: string }) {
  const parts = children.split(/(\s+)/);
  return (
    <>
      {parts.map((part, index) =>
        part.length > BREAKABLE_TOKEN_LENGTH && !/\s/.test(part) ? (
          <Fragment key={index}>
            {Array.from(part).map((char, i) => (
              <Fragment key={i}>{i > 0 && <wbr />}{char}</Fragment>
            ))}
          </Fragment>
        ) : (
          <Fragment key={index}>{part}</Fragment>
        ),
      )}
    </>
  );
}
