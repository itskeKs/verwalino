import { useLayoutEffect, useRef, type ReactNode } from "react";
import "./table.css";
import "./table-xl.css";

/** `wide`: many columns of short values. Words stay whole and the rows stack below 1024 px instead of 900 px.
 *  `wide="xl"`: several columns that hold names of any word length beside fixed ones; the rows stack below 1280 px.
 *  `staticRows`: a row is a record, not a target (the meters and their readings): it takes no hover tint, and a control inside
 *  it tints its row only while it has focus. */
export function DataTable({ children, wide = false, staticRows = false, "aria-label": label }: { children: ReactNode; wide?: boolean | "xl"; staticRows?: boolean; "aria-label"?: string }) {
  const ref = useRef<HTMLTableElement>(null);
  useLayoutEffect(() => {
    const table = ref.current!;
    function labelRows() {
      const headings: string[] = [];
      const occupied: number[] = [];
      for (const row of table.tHead?.rows ?? []) {
        let column = 0;
        for (const cell of row.cells) {
          while (occupied[column] > row.sectionRowIndex) column++;
          for (let i = 0; i < cell.colSpan; i++, column++) {
            headings[column] = cell.textContent.trim();
            occupied[column] = row.sectionRowIndex + (cell.rowSpan || Infinity);
          }
        }
      }
      for (const body of table.tBodies) {
        for (const row of body.rows) {
          let column = 0;
          for (const cell of row.cells) {
            const heading = headings[column];
            if (cell.colSpan === 1 && heading && !cell.hasAttribute("data-label")) cell.dataset.header = heading;
            else delete cell.dataset.header;
            column += cell.colSpan;
          }
        }
      }
    }
    labelRows();
    // Child components can append rows or change a heading without rendering this wrapper.
    const observer = new MutationObserver(labelRows);
    observer.observe(table, { subtree: true, childList: true, characterData: true,
      attributes: true, attributeFilter: ["colspan", "rowspan", "data-label"] });
    return () => observer.disconnect();
  }, []);
  return <div className={wide === "xl" ? "table-wrap table-wrap--wide table-wrap--xl" : wide ? "table-wrap table-wrap--wide" : "table-wrap"} data-static-rows={staticRows || undefined}><table className="data-table" ref={ref} aria-label={label}>{children}</table></div>;
}
