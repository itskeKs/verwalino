import { knowledgeStatusLabels } from "../../lib/domainLabels";
import { ListState } from "../ui/list-state";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { KnowledgeHit, KnowledgeSource } from "../../api/types";
import { searchPropertyKnowledge } from "../../api/endpoints";
import { KnowledgeSourceButton } from "./KnowledgeSourceButton";
import { BreakableText } from "../ui/BreakableText";
import { countOf } from "../../lib/format";
import { unitText } from "../../lib/ruleDisplay";

export function KnowledgeSearch({ propertyId, onSource }: { propertyId: string; onSource: (source: KnowledgeSource) => void }) {
  const [query, setQuery] = useState("");
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(false);
  const [hits, setHits] = useState<KnowledgeHit[]>([]);
  const [error, setError] = useState<string | null>(null);
  const latestRequest = useRef(0);
  const activeController = useRef<AbortController | null>(null);

  const invalidateActiveRequest = useCallback(() => {
    latestRequest.current += 1;
    activeController.current?.abort();
    activeController.current = null;
  }, []);

  useLayoutEffect(() => {
    invalidateActiveRequest();
  }, [invalidateActiveRequest, propertyId]);

  useEffect(() => {
    const requestId = ++latestRequest.current;
    const normalized = query.trim();
    if (!normalized) return;
    const controller = new AbortController();
    activeController.current = controller;
    const timer = window.setTimeout(() => {
      void searchPropertyKnowledge(propertyId, normalized, { includeHistory: false, signal: controller.signal })
        .then((result) => { if (requestId === latestRequest.current) { setHits(result.hits); setError(null); } })
        .catch((reason: unknown) => { if (requestId === latestRequest.current && !(reason instanceof DOMException && reason.name === "AbortError")) setError("Suche konnte nicht geladen werden."); })
        .finally(() => { if (requestId === latestRequest.current) setLoading(false); });
    }, 300);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
      if (activeController.current === controller) activeController.current = null;
    };
  }, [propertyId, query, revision]);

  const onChange = (value: string) => {
    invalidateActiveRequest();
    setQuery(value);
    setLoading(!!value.trim());
    if (!value.trim()) { setHits([]); setError(null); }
  };

  return <section className="knowledge-section grid !gap-4 [&>*]:!my-0" aria-labelledby="knowledge-search-heading">
    <h2 id="knowledge-search-heading">Suche</h2>
    <label className="knowledge-search-label">Gebäudewissen durchsuchen
      <input value={query} onChange={(event) => onChange(event.target.value)} placeholder="z. B. Heizkosten oder 47.732/1.000.000" />
    </label>
    {query.trim() && <ListState flush loading={loading} error={error} retry={() => { setLoading(true); setRevision(value => value + 1); }}
      empty={hits.length ? null : "Keine Treffer für diese Suche gefunden."} />}
    {!loading && !error && hits.length > 0 && <ul className="knowledge-hit-list" aria-label="Suchergebnisse">
      {hits.map((hit) => <li key={hit.id}>
        <strong><BreakableText>{hit.title}</BreakableText></strong> <span className="knowledge-status">{hit.kind === "RULE" ? "Regel" : "Fakt"} · {knowledgeStatusLabels[hit.status]}</span>
        <p><BreakableText>{hit.kind === "FACT" && hit.effect.field_key === "unit_subject_key" ? unitText(hit.summary) : hit.summary}</BreakableText></p>
        <span>{countOf(hit.sources.length, "Quelle", "Quellen")}</span>
        {hit.sources.map((source) => <KnowledgeSourceButton key={source.id} source={source} onSource={onSource} />)}
      </li>)}
    </ul>}
  </section>;
}
