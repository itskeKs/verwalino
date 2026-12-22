import { useLocation } from "react-router-dom";

interface ListAddress {
  pathname: string;
  search: string;
}

/** Carry only the list address when opening a row. */
export function useListReturnState() {
  const { pathname, search } = useLocation();
  return { listReturn: { pathname, search } };
}

function listAddress(state: unknown, path: string): ListAddress | undefined {
  const address = (state as { listReturn?: ListAddress } | null)?.listReturn;
  if (address?.pathname === path && typeof address.search === "string" &&
      (address.search === "" || address.search.startsWith("?")) && !address.search.includes("#")) {
    return { pathname: path, search: address.search };
  }
}

/** Accept only the address of the detail's own list route. */
export function useListReturnAddress(path: string) {
  const { state } = useLocation();
  return listAddress(state, path) ?? path;
}

/** Forward a validated property-list address through the property/unit hop. */
export function useForwardListReturnState(path: string) {
  const { state } = useLocation();
  const address = listAddress(state, path);
  return address ? { listReturn: address } : undefined;
}
