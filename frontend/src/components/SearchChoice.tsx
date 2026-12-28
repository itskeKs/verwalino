import { type ReactNode } from "react";
import { Notice } from "./ui/notice";
import { Select } from "./ui/select";
import { usePagedList } from "../hooks/usePagedList";
import { MoreResults } from "./ListSearch";

/** Bounded setup selector. The selected object survives subsequent searches. `none`: what to tell when nothing at all is on offer
 *  (no search text, nothing chosen), so that an empty list says what is missing and where to set it up. */
export function SearchChoice<T extends { id: string }>({ endpoint, value, onChange, label, display, required = false, none }: {
  endpoint: string; value: T | null; onChange: (value: T | null) => void;
  label: string; display: (value: T) => string; required?: boolean; none?: ReactNode;
}) {
  const page = usePagedList<T>(endpoint);
  const choices = value && !page.items.some(item => item.id === value.id) ? [value, ...page.items] : page.items;
  return <fieldset className="search-choice select-caption-stack" role="presentation">
    {/* One caption for the search and the choice; each control keeps its own name. */}
    <legend>{label}</legend>
    <input aria-label={`${label} suchen`} className="w-full min-w-0" placeholder="Suchen…" type="search" maxLength={100} value={page.query} onChange={e => page.setQuery(e.target.value)} />
    <Select aria-label={label} className="w-full min-w-0" required={required} value={value?.id ?? ""} onChange={e => onChange(choices.find(item => item.id === e.target.value) ?? null)}>
      <option value="">Bitte wählen</option>
      {choices.map(item => <option key={item.id} value={item.id}>{display(item)}</option>)}
    </Select>
    {none && !page.loading && !page.error && !page.query && !value && choices.length === 0 && <Notice tone="info">{none}</Notice>}
    {page.error && <p role="alert" className="error-text">{page.error}</p>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} />
  </fieldset>;
}
