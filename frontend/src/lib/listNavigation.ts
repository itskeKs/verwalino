import { useEffect } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import type { LoginResponse } from "../api/types";
import { openItemsSessionKey } from "./openItemsNavigation";

interface ListAddress {
  pathname: string;
  search: string;
  sessionKey: string;
}

interface ListSearch {
  pathname: string;
  sessionKey: string;
  query: string;
}

/** Legacy free-text parameters are discarded, leaving the other filters intact. */
export function withoutListQuery(search: string): string {
  const params = new URLSearchParams(search);
  if (!params.has("q")) return search;
  params.delete("q");
  const filters = params.toString();
  return filters ? "?" + filters : "";
}

export function readListSearch(state: unknown, path: string, session: LoginResponse | null): ListSearch | undefined {
  const search = (state as { listSearch?: ListSearch } | null)?.listSearch;
  if (session && search?.sessionKey === openItemsSessionKey(session) && search.pathname === path &&
      typeof search.query === "string" && search.query.length <= 100) {
    return { pathname: path, sessionKey: search.sessionKey, query: search.query };
  }
}

/** Carry the current filters and submitted search when opening a row. */
export function useListReturnState() {
  const { pathname, search, hash, state } = useLocation();
  const navigate = useNavigate();
  const { session } = useAuth();
  const filters = withoutListQuery(search);

  // Strip a legacy query even on lists which have only URL filters.
  useEffect(() => {
    if (filters !== search) navigate({ pathname, search: filters, hash }, { replace: true, state });
  }, [filters, search, pathname, hash, state, navigate]);

  return session ? {
    listReturn: { pathname, search: filters, sessionKey: openItemsSessionKey(session) },
    listSearch: readListSearch(state, pathname, session),
  } : undefined;
}

function listAddress(state: unknown, path: string, session: LoginResponse | null): ListAddress | undefined {
  const address = (state as { listReturn?: ListAddress } | null)?.listReturn;
  if (session && address?.sessionKey === openItemsSessionKey(session) && address.pathname === path &&
      typeof address.search === "string" && (address.search === "" || address.search.startsWith("?")) &&
      !address.search.includes("#")) {
    return { pathname: path, search: withoutListQuery(address.search), sessionKey: address.sessionKey };
  }
}

/** Accept only the current session's return state for the detail's own list route. */
export function useListReturnLink(path: string) {
  const { state } = useLocation();
  const { session } = useAuth();
  const address = listAddress(state, path, session);
  const search = address && readListSearch(state, path, session);
  return {
    to: address ? { pathname: address.pathname, search: address.search } : path,
    state: search ? { listSearch: search } : null,
  };
}

/** Forward validated list state through the property/unit hop. */
export function useForwardListReturnState(path: string) {
  const { state } = useLocation();
  const { session } = useAuth();
  const address = listAddress(state, path, session);
  return address ? { listReturn: address, listSearch: readListSearch(state, path, session) } : undefined;
}
