import { useEffect, useState } from "react";

export function ListSearch({ label, onSearch, initialValue = "" }: { label: string; onSearch: (query: string) => void; initialValue?: string }) {
  const [value, setValue] = useState(initialValue);
  useEffect(() => { setValue(initialValue); }, [initialValue]);
  return <form role="search" className="list-search" onSubmit={event => { event.preventDefault(); onSearch(value.trim()); }}>
    <label>{label}<input type="search" value={value} maxLength={100} onChange={event => {
      const next = event.target.value;
      setValue(next);
      if (next === "") onSearch("");
    }} /></label>
    <button className="btn" type="submit">Suchen</button>
  </form>;
}

export function MoreResults({ available, loading, onMore }: { available: boolean; loading: boolean; onMore: () => void }) {
  return available ? <button type="button" className="btn" disabled={loading} onClick={onMore} style={{ marginTop: "1rem" }}>
    {loading ? "Lade…" : "Weitere laden"}
  </button> : null;
}
