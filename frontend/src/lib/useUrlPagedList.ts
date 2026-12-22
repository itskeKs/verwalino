import { useSearchParams } from "react-router-dom";
import { usePagedList } from "../hooks/usePagedList";

export function useUrlPagedList<T extends { id: string }>(endpoint: string, options: { keepOnReload?: boolean } = {}) {
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";

  return usePagedList<T>(endpoint, {
    ...options,
    initialQuery: query,
    onQueryChange: value => {
      if (value === query && (value !== "" || !params.has("q"))) return;
      const next = new URLSearchParams(params);
      if (value) next.set("q", value);
      else next.delete("q");
      setParams(next, { replace: true });
    },
  });
}
