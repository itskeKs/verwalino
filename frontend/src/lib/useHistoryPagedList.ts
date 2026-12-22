import { useLocation, useNavigate } from "react-router-dom";
import { usePagedList } from "../hooks/usePagedList";
import { useAuth } from "../auth/useAuth";
import { openItemsSessionKey } from "./openItemsNavigation";
import { readListSearch, withoutListQuery } from "./listNavigation";

export function useHistoryPagedList<T extends { id: string }>(endpoint: string, options: { keepOnReload?: boolean } = {}) {
  const { pathname, search, hash, state } = useLocation();
  const navigate = useNavigate();
  const { session } = useAuth();
  const query = readListSearch(state, pathname, session)?.query ?? "";

  return usePagedList<T>(endpoint, {
    ...options,
    initialQuery: query,
    onQueryChange: value => {
      if (!session || value.length > 100 || value === query) return;
      navigate({ pathname, search: withoutListQuery(search), hash }, {
        replace: true,
        state: { listSearch: { pathname, sessionKey: openItemsSessionKey(session), query: value } },
      });
    },
  });
}
