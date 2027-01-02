import { useEffect, useState, type ComponentProps } from "react";
import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";

interface ListSearchProps {
  label: string;
  onSearch: (query: string) => void;
  state?: ComponentProps<typeof ListState>;
  initialValue?: string;
}

export function ListSearch({ label, onSearch, state, initialValue = "" }: ListSearchProps) {
  const [value, setValue] = useState(initialValue);
  useEffect(() => { setValue(initialValue); }, [initialValue]);
  return <><form role="search" className="list-search" onSubmit={event => { event.preventDefault(); onSearch(value.trim()); }}>
    <label>{label}<input type="search" value={value} maxLength={100} onChange={event => {
      const next = event.target.value;
      setValue(next);
      if (next === "") onSearch("");
    }} /></label>
    <button className="btn" type="submit">Suchen</button>
  </form>{state && <ListState {...state} />}</>;
}

/** `error`: a further page that did not arrive is refused here, at its button; the top of a long list is out of sight by then. */
export function MoreResults({ available, loading, onMore, error }: { available: boolean; loading: boolean; onMore: () => void; error?: string | null }) {
  return <>
    {error && <Notice tone="error" inView>{error}</Notice>}
    {available ? <div className="actions load-more"><button type="button" className="btn" disabled={loading} onClick={onMore}>
      {loading ? "Wird geladen …" : "Weitere laden"}
    </button></div> : null}
  </>;
}
