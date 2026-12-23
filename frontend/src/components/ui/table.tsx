import { useLayoutEffect, useRef, type ReactNode } from "react";
import "./table.css";

export function DataTable({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLTableElement>(null);
  useLayoutEffect(() => {
    const table = ref.current!;
    function labelRows() {
      const headings = Array.from(table.tHead?.rows[0]?.cells ?? [])
        .flatMap(cell => Array<string>(cell.colSpan).fill(cell.textContent.trim()));
      for (const body of table.tBodies) {
        for (const row of body.rows) {
          let column = 0;
          for (const cell of row.cells) {
            const heading = headings[column];
            if (heading && !cell.hasAttribute("data-label")) cell.dataset.header = heading;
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
      attributes: true, attributeFilter: ["colspan", "data-label"] });
    return () => observer.disconnect();
  }, []);
  return <div className="table-wrap"><table className="data-table" ref={ref}>{children}</table></div>;
}
