import { useEffect, useState, type ComponentProps } from "react";
import { ListState } from "./ui/list-state";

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

export function MoreResults({ available, loading, onMore }: { available: boolean; loading: boolean; onMore: () => void }) {
  return available ? <button type="button" className="btn" disabled={loading} onClick={onMore} style={{ marginTop: "1rem" }}>
    {loading ? "Wird geladen …" : "Weitere laden"}
  </button> : null;
}
