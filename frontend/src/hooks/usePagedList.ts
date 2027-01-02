import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, errorMessage } from "../api/client";

export interface Page<T> { items: T[]; next_cursor: string | null }

interface ListOptions {
  keepOnReload?: boolean;
  initialQuery?: string;
  onQueryChange?: (query: string) => void;
}

export function usePagedList<T extends { id: string }>(endpoint: string, { keepOnReload = false, initialQuery = "", onQueryChange }: ListOptions = {}) {
  const [items, setItems] = useState<T[]>([]);
  const [localQuery, setLocalQuery] = useState(initialQuery);
  // A list with a change callback reads the submitted query from its external owner.
  const query = onQueryChange ? initialQuery : localQuery;
  const setQuery = useCallback((value: string) => {
    if (onQueryChange) onQueryChange(value);
    else setLocalQuery(value);
  }, [onQueryChange]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [accessDenied, setAccessDenied] = useState(false);
  const [revision, setRevision] = useState(0);
  const request = useRef<AbortController | null>(null);
  const previousFetch = useRef<typeof fetchPage | null>(null);
  const loadedPages = useRef(1);
  // Which request failed decides the retry: a lost next page continues at the cursor, a lost reload starts again.
  const moreFailed = useRef(false);

  const fetchPage = useCallback((controller: AbortController, cursor?: string) => {
    const url = new URL(endpoint, window.location.origin);
    url.searchParams.set("q", query);
    if (cursor) url.searchParams.set("cursor", cursor);
    return api.get<Page<T>>(`${url.pathname}${url.search}`, { signal: controller.signal });
  }, [endpoint, query]);

  useEffect(() => {
    const controller = new AbortController();
    request.current = controller;
    void Promise.resolve().then(async () => {
      if (controller.signal.aborted) return;
      setLoading(true);
      setError(null);
      moreFailed.current = false;
      if (!keepOnReload || previousFetch.current !== fetchPage) {
        setItems([]);
        setNextCursor(null);
        loadedPages.current = 1;
      }
      previousFetch.current = fetchPage;
      try {
        let page = await fetchPage(controller);
        const refreshed = [...page.items];
        let count = 1;
        // Refresh the pages already opened, so saving a later row cannot collapse the list.
        while (keepOnReload && count < loadedPages.current && page.next_cursor && !controller.signal.aborted) {
          page = await fetchPage(controller, page.next_cursor);
          refreshed.push(...page.items);
          count++;
        }
        if (!controller.signal.aborted) {
          setAccessDenied(false);
          setItems([...new Map(refreshed.map(item => [item.id, item])).values()]);
          setNextCursor(page.next_cursor);
          loadedPages.current = count;
        }
      } catch (e) {
        if (!controller.signal.aborted) {
          if (e instanceof ApiError && [401, 403, 404].includes(e.status)) { setAccessDenied(true); setItems([]); setNextCursor(null); }
          setError(errorMessage(e));
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    });
    return () => { controller.abort(); request.current?.abort(); };
  }, [fetchPage, revision, keepOnReload]);

  const loadMore = useCallback(async () => {
    if (loading || !nextCursor) return;
    // Cancel on query change or unmount, including a pending continuation.
    const controller = new AbortController();
    request.current?.abort();
    request.current = controller;
    setLoading(true);
    setError(null);
    moreFailed.current = false;
    try {
      const page = await fetchPage(controller, nextCursor);
      if (!controller.signal.aborted) {
        setItems(previous => [...new Map([...previous, ...page.items].map(item => [item.id, item])).values()]);
        loadedPages.current++;
        setNextCursor(page.next_cursor);
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        if (keepOnReload && e instanceof ApiError && [401, 403, 404].includes(e.status)) { setAccessDenied(true); setItems([]); setNextCursor(null); }
        moreFailed.current = true;
        setError(errorMessage(e));
      }
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [fetchPage, loading, nextCursor, keepOnReload]);

  const reload = useCallback(() => setRevision(value => value + 1), []);
  const retry = useCallback(() => { if (moreFailed.current) void loadMore(); else reload(); }, [loadMore, reload]);
  return { items, query, setQuery, loading, error, accessDenied, nextCursor, loadMore, reload, retry };
}
