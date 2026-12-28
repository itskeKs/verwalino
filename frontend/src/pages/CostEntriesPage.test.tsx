import { chooseOption, nativeSelect } from "../test/select";
/**
 * Tests for costVocabulary.ts — validates that UI values are correctly
 * converted to DB values (and back) as required by T02.
 */

import { afterEach, beforeEach, describe, it, expect, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import type { Mock, MockInstance } from "vitest";
import { AuthCtx } from "../auth/useAuth";
import { CostEntriesPage } from "./CostEntriesPage";
import {
  toDbApportionability,
  fromDbApportionability,
  toDbDistributionKey,
  fromDbDistributionKey,
  APPORTIONABILITY_LABELS,
  DISTRIBUTION_KEY_LABELS,
} from "../lib/costVocabulary";

const adminAuth = { loading: false, session: { user_id: "admin", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() };

describe("costVocabulary", () => {
  describe("apportionability labels", () => {
    it("has entries for full, partial, none", () => {
      expect(APPORTIONABILITY_LABELS.full).toBe("Voll umlagefähig");
      expect(APPORTIONABILITY_LABELS.partial).toBe("Teilweise umlagefähig");
      expect(APPORTIONABILITY_LABELS.none).toBe("Nicht umlagefähig");
    });

    it("has entries for additional DB values", () => {
      expect(APPORTIONABILITY_LABELS.extern_pruefen).toBe("Umlagefähig extern prüfen");
      expect(APPORTIONABILITY_LABELS.gemischt_pruefen).toBe("Gemischt prüfen");
      expect(APPORTIONABILITY_LABELS.manuell_pruefen).toBe("Manuell prüfen");
    });
  });

  describe("toDbApportionability", () => {
    it("converts full to UMLAGEFAEHIG", () => {
      expect(toDbApportionability("full")).toBe("UMLAGEFAEHIG");
    });

    it("converts partial to TEILWEISE_PRUEFEN", () => {
      expect(toDbApportionability("partial")).toBe("TEILWEISE_PRUEFEN");
    });

    it("converts none to NICHT_UMLAGEFAEHIG", () => {
      expect(toDbApportionability("none")).toBe("NICHT_UMLAGEFAEHIG");
    });

    it("passes through unknown DB values unchanged", () => {
      expect(toDbApportionability("GEMISCHT_PRUEFEN")).toBe("GEMISCHT_PRUEFEN");
    });
  });

  describe("fromDbApportionability", () => {
    it("converts UMLAGEFAEHIG to full", () => {
      expect(fromDbApportionability("UMLAGEFAEHIG")).toBe("full");
    });

    it("converts TEILWEISE_PRUEFEN to partial", () => {
      expect(fromDbApportionability("TEILWEISE_PRUEFEN")).toBe("partial");
    });

    it("converts NICHT_UMLAGEFAEHIG to none", () => {
      expect(fromDbApportionability("NICHT_UMLAGEFAEHIG")).toBe("none");
    });

    it("passes through unknown DB values unchanged", () => {
      expect(fromDbApportionability("IRGENDWAS")).toBe("IRGENDWAS");
    });
  });

  describe("distribution key labels", () => {
    it("has entries for all keys", () => {
      expect(DISTRIBUTION_KEY_LABELS[""]).toBe("(kein)");
      expect(DISTRIBUTION_KEY_LABELS.MEA).toBe("Miteigentumsanteile (MEA)");
      expect(DISTRIBUTION_KEY_LABELS.AREA).toBe("Fläche");
      expect(DISTRIBUTION_KEY_LABELS.HEATED_AREA).toBe("Beheizte Fläche");
      expect(DISTRIBUTION_KEY_LABELS.UNIT_COUNT).toBe("Einheiten");
      expect(DISTRIBUTION_KEY_LABELS.PERSON_COUNT).toBe("Personen");
      expect(DISTRIBUTION_KEY_LABELS.CONSUMPTION).toBe("Verbrauch");
      expect(DISTRIBUTION_KEY_LABELS.EXTERNAL).toBe("Extern");
      expect(DISTRIBUTION_KEY_LABELS.MANUAL).toBe("Manuell");
    });
  });

  describe("toDbDistributionKey", () => {
    it("converts AREA to WOHNFLAECHE", () => {
      expect(toDbDistributionKey("AREA")).toBe("WOHNFLAECHE");
    });

    it("converts HEATED_AREA to BEHEIZTE_FLAECHE", () => {
      expect(toDbDistributionKey("HEATED_AREA")).toBe("BEHEIZTE_FLAECHE");
    });

    it("converts UNIT_COUNT to EINHEIT", () => {
      expect(toDbDistributionKey("UNIT_COUNT")).toBe("EINHEIT");
    });

    it("converts PERSON_COUNT to PERSONENZAHL", () => {
      expect(toDbDistributionKey("PERSON_COUNT")).toBe("PERSONENZAHL");
    });

    it("converts CONSUMPTION to VERBRAUCH", () => {
      expect(toDbDistributionKey("CONSUMPTION")).toBe("VERBRAUCH");
    });

    it("converts EXTERNAL to EXTERNE_ABRECHNUNG", () => {
      expect(toDbDistributionKey("EXTERNAL")).toBe("EXTERNE_ABRECHNUNG");
    });

    it("converts MANUAL to MANUELLER_BETRAG", () => {
      expect(toDbDistributionKey("MANUAL")).toBe("MANUELLER_BETRAG");
    });

    it("passes through MEA and empty string unchanged", () => {
      expect(toDbDistributionKey("MEA")).toBe("MEA");
      expect(toDbDistributionKey("")).toBe("");
    });
  });

  describe("fromDbDistributionKey", () => {
    it("converts WOHNFLAECHE to AREA", () => {
      expect(fromDbDistributionKey("WOHNFLAECHE")).toBe("AREA");
    });

    it("converts BEHEIZTE_FLAECHE to HEATED_AREA", () => {
      expect(fromDbDistributionKey("BEHEIZTE_FLAECHE")).toBe("HEATED_AREA");
    });

    it("converts EINHEIT to UNIT_COUNT", () => {
      expect(fromDbDistributionKey("EINHEIT")).toBe("UNIT_COUNT");
    });

    it("converts PERSONENZAHL to PERSON_COUNT", () => {
      expect(fromDbDistributionKey("PERSONENZAHL")).toBe("PERSON_COUNT");
    });

    it("converts VERBRAUCH to CONSUMPTION", () => {
      expect(fromDbDistributionKey("VERBRAUCH")).toBe("CONSUMPTION");
    });

    it("converts EXTERNE_ABRECHNUNG to EXTERNAL", () => {
      expect(fromDbDistributionKey("EXTERNE_ABRECHNUNG")).toBe("EXTERNAL");
    });

    it("converts MANUELLER_BETRAG to MANUAL", () => {
      expect(fromDbDistributionKey("MANUELLER_BETRAG")).toBe("MANUAL");
    });

    it("passes through MEA and empty string unchanged", () => {
      expect(fromDbDistributionKey("MEA")).toBe("MEA");
      expect(fromDbDistributionKey("")).toBe("");
    });
  });

  describe("round-trip conversion", () => {
    it("UI value → DB → UI returns original for all apportionability values", () => {
      for (const ui of ["full", "partial", "none"]) {
        expect(fromDbApportionability(toDbApportionability(ui))).toBe(ui);
      }
    });

    it("UI value → DB → UI returns original for all distribution keys", () => {
      for (const ui of ["", "MEA", "AREA", "HEATED_AREA", "UNIT_COUNT", "PERSON_COUNT", "CONSUMPTION", "EXTERNAL", "MANUAL"]) {
        expect(fromDbDistributionKey(toDbDistributionKey(ui))).toBe(ui);
      }
    });
  });
});


describe("T40 filtered list CSV", () => {
  const route = "/api/cost-entries";
  const outputName = "Listensumme Brutto";
  const row = (id: string, amount: string) => ({ id, gross_amount: amount, property_id: "property", cost_category_id: "category", invoice_date: "2026-01-01", status: "needs_review", source: "MANUAL" });
  const response = (data: unknown) => new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json" } });
  function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason: unknown) => void;
    const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
    return { promise, resolve, reject };
  }
  let rows: unknown[];
  let fetchMock: Mock<(input: string, options?: RequestInit) => Promise<Response>>;
  let click: MockInstance<() => void>;
  let createUrl: Mock<(blob: Blob | MediaSource) => string>;
  let revokeUrl: Mock<(url: string) => void>;
  const originalCreate = URL.createObjectURL;
  const originalRevoke = URL.revokeObjectURL;
  beforeEach(() => {
    rows = [row("in", "700.00"), row("out", "-575.00")];
    fetchMock = vi.fn(async (input: string, options?: RequestInit) => {
      if (options?.method && options.method !== "GET") throw new Error("No writes expected");
      if (input.startsWith(route + "/export.csv")) return new Response("\ufeffID;Betrag\r\n");
      if (input.split("?")[0] === route) return response(rows);
      if (input === "/api/bank-accounts") return response([{ id: "account", label: "Konto", property_id: "property" }]);
      if (input === "/api/properties") return response([{ id: "property", name: "Haus" }]);
      return response([]);
    });
    vi.stubGlobal("fetch", fetchMock);
    createUrl = vi.fn().mockReturnValue("blob:test-csv");
    revokeUrl = vi.fn();
    URL.createObjectURL = createUrl;
    URL.revokeObjectURL = revokeUrl;
    click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  });
  afterEach(() => {
    cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals();
    URL.createObjectURL = originalCreate; URL.revokeObjectURL = originalRevoke;
  });
  function open(query = "") { return render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "reader", organization_id: "org", role: "READ_ONLY" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/kosten" + query]}><CostEntriesPage /></MemoryRouter></AuthCtx.Provider>); }
  const csv = () => screen.getByRole("button", { name: "CSV herunterladen" });
  const exportCalls = () => fetchMock.mock.calls.filter(([url]) => url.startsWith(route + "/export.csv"));
  async function loaded() { await screen.findByRole("status", { name: outputName }); }

  it("lets a property name without a space break after any character inside its cell, so no name can widen the table past its card", async () => {
    const name = "H".repeat(95);
    const handler = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input: string, options?: RequestInit) => input === "/api/properties" ? response([{ id: "property", name }]) : handler(input, options));
    open(); await loaded();
    const cell = (await screen.findAllByRole("cell", { name }))[0];
    expect(cell.querySelector(".breakable-token")).toHaveTextContent(name);
    expect(cell.querySelector(".cell-name")).toBeNull();
  });

  it.each(["list", "change event"])("keeps the loaded list and CSV usable when reselecting the same status with %s", async method => {
    function CurrentUrl() {
      const location = useLocation();
      return <span data-testid="current-url">{location.search}{location.hash}</span>;
    }
    rows = [
      { ...row("in", "700.00"), status: "confirmed" },
      { ...row("out", "-575.00"), status: "confirmed" },
    ];
    const query = "?status=confirmed&property_id=property&keep=a%2Fb#selection";
    render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={["/kosten" + query]}><CostEntriesPage /><CurrentUrl /></MemoryRouter></AuthCtx.Provider>);
    await loaded();
    const table = screen.getByRole("table");
    const tableBefore = table.innerHTML;
    const status = screen.getByRole("combobox", { name: "Statusfilter" });
    expect(nativeSelect(status)).toHaveValue("confirmed");
    if (method === "list") chooseOption(status, "confirmed");
    else chooseOption(nativeSelect(status), "confirmed");
    await loaded();
    expect(screen.queryByText("Lade...")).not.toBeInTheDocument();
    expect(screen.getByRole("table")).toBe(table);
    expect(table.innerHTML).toBe(tableBefore);
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("125,00 €");
    expect(screen.getByTestId("current-url").textContent).toBe(query);
    expect(csv()).toBeEnabled();
    expect(fetchMock.mock.calls.filter(([url]) => url.split("?")[0] === route)).toHaveLength(1);
    fireEvent.click(csv());
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    const listUrl = fetchMock.mock.calls.find(([url]) => url.split("?")[0] === route)![0];
    expect(exportCalls()[0][0]).toBe(route + "/export.csv" + listUrl.slice(route.length));
  });

  it("names each filter exactly and displays the signed sum of all displayed statuses, not a bank balance", async () => {
    open();
    for (const label of ["Statusfilter", "Objektfilter"]) expect(screen.getByRole("combobox", { name: label })).toBeInTheDocument();
    expect(csv()).toBeDisabled();
    await loaded();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("125,00 €");
    expect(screen.getByText(/angezeigten.*Zeilen/)).toBeInTheDocument();
    expect(exportCalls()).toHaveLength(0);
    expect(csv()).toBeEnabled();
  });

  it("downloads the backend Blob with precisely the visible list filters, a safe filename, and revocation", async () => {
    open("?status=confirmed&property_id=property&ignored=private&lease_agreement_id=hidden"); await loaded();
    fireEvent.click(csv());
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    const listUrl = fetchMock.mock.calls.find(([url]) => url.split("?")[0] === route)![0];
    expect(exportCalls()[0][0]).toBe(route + "/export.csv" + listUrl.slice(route.length));
    expect(exportCalls()[0][1]!.credentials).toBe("include");
    expect(Array.from(new Uint8Array(await (createUrl.mock.calls[0][0] as Blob).arrayBuffer()))).toEqual(Array.from(new TextEncoder().encode("\ufeffID;Betrag\r\n")));
    const anchor = click.mock.instances[0] as HTMLAnchorElement;
    expect(anchor.download).toBe("kosten.csv");
    expect(anchor.href).toBe("blob:test-csv");
    expect(anchor.isConnected).toBe(false);
    expect(revokeUrl).toHaveBeenCalledWith("blob:test-csv");
  });

  it("uses exact large signed cents beyond the individual amount limit", async () => {
    rows = [row("one", "999999999999.99"), row("two", "999999999999.99"), row("out", "0.01")];
    open(); await loaded();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("1.999.999.999.999,99 €");
  });

  it("aggregates cents above Number.MAX_SAFE_INTEGER without losing a cent", async () => {
    rows = [...Array.from({ length: 100 }, (_, index) => row(`large-${index}`, "999999999999.99")), row("out", "0.01")];
    open(); await loaded();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("99.999.999.999.999,01 €");
  });

  it("keeps negative corrections exact", async () => {
    rows = [row("one", "-0.03"), row("two", "0.01")]; open(); await loaded();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("-0,02 €");
  });

  it("allows successful empty datasets to download their CSV header", async () => {
    rows = []; open(); await loaded(); fireEvent.click(csv());
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("0,00 €");
  });

  it.each([403, 404, 409, 422, "network"] as const)("keeps the list readable after export rejection %s and allows retry, including read-only callers", async status => {
    open(); await loaded();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, options?: RequestInit) => {
      if (url.includes("export.csv")) {
        if (status === "network") throw new Error("Netzwerkfehler");
        return new Response(JSON.stringify({ detail: "CSV nicht erlaubt" }), { status });
      }
      return defaultFetch(url, options);
    });
    fireEvent.click(csv());
    await screen.findByRole("alert");
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("125,00 €");
    expect(click).not.toHaveBeenCalled(); expect(createUrl).not.toHaveBeenCalled();
    expect(csv()).toBeEnabled();
    fetchMock.mockImplementation(defaultFetch);
    fireEvent.click(csv()); await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  });

  it("does not export after a failed list or lookup and offers list retry", async () => {
    fetchMock.mockRejectedValue(new Error("Liste fehlgeschlagen")); open();
    await screen.findByText(/Liste nicht verfügbar\. Der Server ist nicht erreichbar\./); expect(csv()).toBeDisabled();
    expect(screen.queryByRole("status", { name: outputName })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Erneut laden" })).toBeEnabled();
    expect(exportCalls()).toHaveLength(0);
  });

  it("blocks export until lookup Promise.all has completed", async () => {
    const pending = deferred<Response>();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => url === "/api/properties" ? pending.promise : defaultFetch(url, options));
    open(); await act(async () => {}); expect(csv()).toBeDisabled();
    await act(async () => pending.resolve(response([{ id: "property", name: "Haus" }])));
    await loaded(); expect(csv()).toBeEnabled();
  });

  // In the order the server lists them, by the names of their persons.
  const vendors = [
    { id: "0b7d4e5f-0000-4000-8000-000000000002", person_id: "p-adler", tax_id: null, vat_id: null, notes: "" },
    { id: "9f3a1c2e-0000-4000-8000-000000000001", person_id: "p-zander", tax_id: null, vat_id: "DE999999999", notes: "" },
  ];
  const persons = [
    { id: "p-zander", first_name: "", last_name: "Zander", company_name: "Zander Haustechnik GmbH", city: "Potsdam" },
    { id: "p-adler", first_name: "Ada", last_name: "Adler", company_name: null, city: "Berlin" },
  ];
  async function vendorOptions(personAnswer: () => Response) {
    const handler = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input: string, options?: RequestInit) => {
      if (input === "/api/vendors") return response(vendors);
      if (input === "/api/persons") return personAnswer();
      return handler(input, options);
    });
    open(); await loaded();
    fireEvent.click(screen.getByRole("button", { name: "+ Neue Kostenposition" }));
    return Array.from(nativeSelect(screen.getByRole("combobox", { name: "Dienstleister" })).options, option => option.text);
  }

  it("offers each vendor by the person's name and town", async () => {
    expect(await vendorOptions(() => response(persons))).toEqual(["Kein Dienstleister", "Ada Adler · Berlin", "Zander Haustechnik GmbH (Zander) · Potsdam"]);
  });

  it("numbers the vendors, never showing an id, when the persons cannot be read", async () => {
    expect(await vendorOptions(() => new Response("{}", { status: 403 }))).toEqual(["Kein Dienstleister", "Dienstleister 1", "Dienstleister 2 · USt-IdNr. DE999999999"]);
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("125,00 €");
  });

  it("asks for a property and a category without dashes and never names a property by its id", async () => {
    rows = [{ ...row("in", "700.00"), property_id: "3c9a7f10-1111-4000-8000-000000000003" }];
    open(); await loaded();
    expect(screen.getByRole("cell", { name: "Objekt nicht verfügbar" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Brutto" })).toHaveClass("numeric");
    fireEvent.click(screen.getByRole("button", { name: "+ Neue Kostenposition" }));
    for (const [field, placeholder] of [["Objekt *", "Objekt wählen"], ["Kategorie *", "Kategorie wählen"]])
      expect(nativeSelect(screen.getByRole("combobox", { name: field })).options[0].text).toBe(placeholder);
  });

  it.each(["resolve", "reject"])("ignores stale list %s, including sums and export query", async outcome => {
    const old = deferred<Response>();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => url === route ? old.promise : defaultFetch(url, options));
    open();
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "confirmed");
    await loaded();
    await act(async () => { if (outcome === "resolve") old.resolve(response([row("old", "999.00")])); else old.reject(new Error("Veralteter Fehler")); });
    expect(screen.queryByText(/Veralteter Fehler/)).not.toBeInTheDocument();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("125,00 €");
    fireEvent.click(csv()); await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(exportCalls()[0][0]).toContain("status=confirmed");
  });

  it.each(["resolve", "reject"])("invalidates a pending export on filter change, late %s is inert", async outcome => {
    const pending = deferred<Response>(); open(); await loaded();
    fetchMock.mockImplementationOnce(() => pending.promise);
    fireEvent.click(csv()); fireEvent.click(csv()); expect(exportCalls()).toHaveLength(1);
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "confirmed");
    await loaded();
    await act(async () => { if (outcome === "resolve") pending.resolve(new Response("old")); else pending.reject(new Error("Veralteter Export")); });
    expect(click).not.toHaveBeenCalled(); expect(createUrl).not.toHaveBeenCalled();
    expect(screen.queryByText(/Veralteter Export/)).not.toBeInTheDocument();
    expect(csv()).toBeEnabled();
  });

  it("ignores the old export rejection while a newer export is pending", async () => {
    const old = deferred<Response>(); const latest = deferred<Response>();
    open(); await loaded();
    fetchMock.mockImplementationOnce(() => old.promise); fireEvent.click(csv());
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "confirmed");
    await loaded();
    fetchMock.mockImplementationOnce(() => latest.promise); fireEvent.click(csv());
    await act(async () => old.reject(new Error("Alter Exportfehler")));
    expect(csv()).toBeDisabled(); expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await act(async () => latest.resolve(new Response("current")));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(csv()).toBeEnabled();
  });

  it("does not show or export the previous success when the next list fails, and can retry", async () => {
    open(); await loaded();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementationOnce(async () => { throw new Error("Aktuelle Liste fehlgeschlagen"); });
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "confirmed");
    await screen.findByText(/Liste nicht verfügbar\. Der Server ist nicht erreichbar\./);
    expect(csv()).toBeDisabled(); expect(screen.queryByRole("status", { name: outputName })).not.toBeInTheDocument();
    fetchMock.mockImplementation(defaultFetch);
    fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
    await loaded(); expect(csv()).toBeEnabled();
  });

  it.each(["resolve", "reject"])("ignores export %s after unmount", async outcome => {
    const pending = deferred<Response>(); const view = open(); await loaded();
    fetchMock.mockImplementationOnce(() => pending.promise); fireEvent.click(csv()); view.unmount();
    await act(async () => { if (outcome === "resolve") pending.resolve(new Response("old")); else pending.reject(new Error("late")); });
    expect(click).not.toHaveBeenCalled(); expect(createUrl).not.toHaveBeenCalled();
  });

  it.each([["Statusfilter", "confirmed"], ["Objektfilter", "property"]])("blocks a current list and pending download synchronously when %s changes", async (label, value) => {
    const pendingExport = deferred<Response>(); const pendingList = deferred<Response>();
    open(); await loaded();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => {
      if (url.includes("export.csv")) return pendingExport.promise;
      if (url.startsWith(route)) return pendingList.promise;
      return defaultFetch(url, options);
    });
    fireEvent.click(csv());
    chooseOption(screen.getByRole("combobox", { name: label }), value);
    expect(csv()).toBeDisabled(); expect(screen.queryByRole("status", { name: outputName })).not.toBeInTheDocument();
    await act(async () => pendingExport.resolve(new Response("old")));
    expect(click).not.toHaveBeenCalled(); expect(csv()).toBeDisabled();
    await act(async () => pendingList.resolve(response([row("new", "12.34")])));
    await loaded(); expect(csv()).toBeEnabled();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("12,34 €");
  });

  it.each(["resolve", "reject"])("does not allow a stale lookup %s to overwrite current rows or error", async outcome => {
    const oldLookup = deferred<Response>();
    const defaultFetch = fetchMock.getMockImplementation()!;
    let calls = 0;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => {
      if (url === "/api/properties" && calls++ === 0) return oldLookup.promise;
      return defaultFetch(url, options);
    });
    open();
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "confirmed");
    await loaded();
    await act(async () => { if (outcome === "resolve") oldLookup.resolve(response([{ id: "old", name: "Veraltetes Haus" }])); else oldLookup.reject(new Error("Alter Lookupfehler")); });
    expect(screen.queryByText(/Veraltetes Haus|Alter Lookupfehler/)).not.toBeInTheDocument();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("125,00 €");
    expect(csv()).toBeEnabled();
  });

  it.each(["resolve", "reject"])("does not update a list after unmount (%s)", async outcome => {
    const pending = deferred<Response>();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => url === route ? pending.promise : defaultFetch(url, options));
    const view = open(); view.unmount();
    await act(async () => { if (outcome === "resolve") pending.resolve(response(rows)); else pending.reject(new Error("late list")); });
    expect(exportCalls()).toHaveLength(0); expect(click).not.toHaveBeenCalled();
  });

  it("guards an old export click in the same React batch as a filter change", async () => {
    open(); await loaded();
    const button = csv();
    act(() => {
      chooseOption(nativeSelect(screen.getByRole("combobox", { name: "Statusfilter" })), "confirmed");
      fireEvent.click(button);
    });
    await loaded(); expect(exportCalls()).toHaveLength(0);
  });

  it("revokes and removes the anchor even if clicking fails, then permits retry", async () => {
    open(); await loaded(); click.mockImplementationOnce(() => { throw new Error("Download fehlgeschlagen"); });
    fireEvent.click(csv()); await screen.findByRole("alert");
    expect(revokeUrl).toHaveBeenCalledWith("blob:test-csv");
    expect(document.querySelector("a[download]")).toBeNull(); expect(csv()).toBeEnabled();
  });
});

describe("German cost money inputs", () => {
  let fetchMock: Mock;
  beforeEach(() => {
    fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const body = options?.method === "POST" ? { id: "new-cost", ...JSON.parse(options.body as string) } :
        url.startsWith("/api/accounting-scopes") ? { items: [], next_cursor: null } :
        url === "/api/properties" ? [{ id: "property", name: "Testhaus" }] :
        url === "/api/cost-categories" ? [{ id: "category", code: "STROM", label: "Strom", plan_version: 1, tenant_apportionability_default: "UMLAGEFAEHIG" }] : [];
      return new Response(JSON.stringify(body), { status: options?.method === "POST" ? 201 : 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
  async function form() {
    render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "admin", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><CostEntriesPage /></MemoryRouter></AuthCtx.Provider>);
    fireEvent.click(await screen.findByRole("button", { name: /Neue Kostenposition/ }));
    await screen.findAllByRole("option", { hidden: true, name: "Testhaus" });
    chooseOption(screen.getByLabelText("Objekt *"), "property");
    chooseOption(screen.getByLabelText("Kategorie *"), "category");
    for (const label of ["Rechnungsdatum *", "Leistungszeitraum von *", "Leistungszeitraum bis *"]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value: "2026-01-01" } });
    }
    fireEvent.change(screen.getByLabelText("Bruttobetrag *"), { target: { value: "60,00" } });
  }
  const writes = () => fetchMock.mock.calls.filter(([, options]) => options?.method === "POST");
  it("offers the complete apportionability vocabulary", async () => {
    await form();
    const select = nativeSelect(screen.getByLabelText("Umlagefähigkeit *"));
    expect(Array.from(select.options, option => option.label)).toEqual(Object.values(APPORTIONABILITY_LABELS));
  });
  it("requires the invoice date and shows German feedback before saving", async () => {
    await form();
    const date = screen.getByLabelText("Rechnungsdatum *");
    fireEvent.change(date, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Bitte geben Sie ein Datum ein.");
    expect(date).toHaveFocus();
    expect(writes()).toHaveLength(0);
  });
  it("sends canonical strings for comma and grouped cost inputs and retains optional zeros", async () => {
    await form();
    for (const [label, value] of [["USt-Betrag", "0,00"], ["USt-Satz (%)", "19,00"], ["Umlagefähiger Betrag (Mieter)", "2.250,00"]]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(JSON.parse(writes()[0][1].body)).toMatchObject({ gross_amount: "60.00", vat_amount: "0.00", vat_rate: "19.00", apportionable_tenant_amount: "2250.00" });
  });
  it.each(["Bruttobetrag *", "USt-Betrag", "USt-Satz (%)", "Umlagefähiger Betrag (Mieter)"])("blocks invalid %s with a German field error", async label => {
    await form();
    const input = screen.getByLabelText(label);
    fireEvent.change(input, { target: { value: "abc" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/gültigen/);
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveValue("abc");
    expect(writes()).toHaveLength(0);
  });
});
