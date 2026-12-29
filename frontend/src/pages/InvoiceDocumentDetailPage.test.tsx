import { APPORTIONABILITY_LABELS } from "../lib/costVocabulary";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { InvoiceDocumentDetailPage } from "./InvoiceDocumentDetailPage";
import { api, ApiError } from "../api/client";
import * as endpoints from "../api/endpoints";
import type { CostCategory, InvoiceDocument, Property } from "../api/types";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("submits the source and retains the same key and form after uncertain failure", async () => {
  const attempts: RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/cost-entries") {
      attempts.push(init!);
      return attempts.length === 1 ? json({ detail: "Retry required" }, 503) : json({ id: "cost-1" }, 201);
    }
    if (url.endsWith("/model-usage")) return json({ stages: [], total: null });
    if (url === "/api/cost-categories") return json([{ id: "cat-1", code: "WASSER", label: "Wasser", plan_version: 1, tenant_apportionability_default: "UMLAGEFAEHIG" }]);
    if (url === "/api/properties") return json([{ id: "property-1", name: "Testhaus" }]);
    if (url.startsWith("/api/accounting-scopes/page")) return json({ items: [{ id: "scope-1", label: "Mietbereich", scope_type: "MIET", valid_from: "2025-01-01", valid_to: null }], next_cursor: null });
    return json({ id: "doc-1", chain_root_id: "doc-1", status: "active", cost_entry_id: null, version: 1, content_byte_size: 100, content_sha256: "a".repeat(64), extraction_payload: { suggested_category_code: "WASSER", gross_amount: "100.00", invoice_date: "2025-06-01", service_period_from: "2025-01-01", service_period_to: "2025-12-31" } });
  }));
  render(<MemoryRouter initialEntries={["/belege/doc-1"]}><Routes>
    <Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} />
    <Route path="/kosten/:id" element={<p>Saved cost</p>} />
  </Routes></MemoryRouter>);
  fireEvent.click(await screen.findByText("Kostenposition erstellen"));
  chooseOption(screen.getByLabelText("Objekt *"), "property-1");
  await screen.findByRole("option", { hidden: true, name: /Mietbereich/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope-1");
  fireEvent.click(screen.getByText("Entwurf erstellen"));
  await screen.findByText("Retry required");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope-1");
  expect(nativeSelect(screen.getByLabelText("Objekt *"))).toHaveValue("property-1");
  fireEvent.click(screen.getByText("Entwurf erstellen"));
  await screen.findByText("Saved cost");
  await waitFor(() => expect(attempts).toHaveLength(2));
  expect(JSON.parse(attempts[0].body as string).source_document_id).toBe("doc-1");
  expect(JSON.parse(attempts[0].body as string).accounting_scope_id).toBe("scope-1");
  const firstKey = new Headers(attempts[0].headers).get("Idempotency-Key");
  expect(firstKey).toBeTruthy();
  expect(new Headers(attempts[1].headers).get("Idempotency-Key")).toBe(firstKey);
});

it("shows a failed extraction as stored original and queues a retry without a cost", async () => {
  let retried = false;
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/cost-categories" || url === "/api/properties") return json([]);
    if (url.endsWith("/model-usage")) return json({ stages: [], total: null });
    if (url.endsWith("/retry")) retried = true;
    return json({ id: "doc-1", chain_root_id: "doc-1", status: "active", released_at: null,
      cost_entry_id: null, version: 1, content_byte_size: 100, content_sha256: "a".repeat(64),
      processing_status: retried ? "queued" : "timeout", processing_error_code: "ocr_timeout", extraction_payload: null });
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<MemoryRouter initialEntries={["/belege/doc-1"]}><Routes>
    <Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} />
  </Routes></MemoryRouter>);
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Zeitlimit erreicht"));
  expect(screen.getByText("Dokument ansehen")).toHaveAttribute("href", "/api/invoice-documents/doc-1/content");
  fireEvent.click(screen.getByText("Verarbeitung erneut starten"));
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Gespeichert"));
  expect(fetchMock.mock.calls.some(([url]) => url === "/api/cost-entries")).toBe(false);
});

afterEach(() => vi.restoreAllMocks());

it.each(["Objekt *", "Kategorie *", "Umlagefähigkeit *"])("explicitly labels the active invoice draft's %s without including options", async name => {
  const document: InvoiceDocument = {
    id: "doc-label", organization_id: "org", cost_entry_id: null, storage_backend: "local",
    original_filename: "Rechnung.pdf", mime_type: "application/pdf", content_byte_size: 100,
    content_sha256: "a".repeat(64), version: 1, supersedes_id: null, chain_root_id: "doc-label",
    status: "active", released_at: null, released_by: null, retention_until: null, superseded_at: null,
    processing_status: "succeeded", processing_error_code: null,
    extraction_payload: {
      vendor_name: "Wasserwerk", invoice_date: "2026-06-30", document_number: "R-2026-1", gross_amount: "100.00",
      vat_amount: null, vat_rate: null, service_period_from: "2026-01-01", service_period_to: "2026-12-31",
      suggested_category_code: "WASSER", confidence: 0.9, field_confidences: {}, raw_text: "Wasserrechnung",
    },
  };
  const property: Property = { id: "property-weg", name: "WEG Haus", street: "Weg 1", zip_code: "10115", city: "Berlin", management_type: "WEG", fiscal_year_start_month: 1, mea_denominator: 1000, mea_scale_status: "CONFIRMED" };
  const category: CostCategory = { id: "cat-water", plan_version: 1, code: "WASSER", label: "Wasser", cost_group: "BEWIRTSCHAFTUNG", tenant_apportionability_default: "UMLAGEFAEHIG", owner_billing_relevant_default: true, owner_distribution_key_default: "MEA", tenant_distribution_key_default: null, reserve_relevant: false, legal_hint: null, sort_order: 1, is_active: true };
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/invoice-documents/doc-label") return document as never;
    if (path.endsWith("/model-usage")) return { stages: [], total: null } as never;
    if (path === "/api/cost-categories") return [category] as never;
    if (path === "/api/properties") return [property] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  render(<MemoryRouter initialEntries={["/belege/doc-label"]}><Routes>
    <Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} />
  </Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Kostenposition erstellen" }));
  const select = screen.getByRole("combobox", { name });
  expect(select).toHaveAttribute("aria-label", name);
  expect(select).toHaveAccessibleName(name);
  const choice = name === "Objekt *" ? property.id : name === "Kategorie *" ? category.id : "TEILWEISE_PRUEFEN";
  chooseOption(select, choice);
  expect(nativeSelect(select)).toHaveValue(choice);
});

async function openInvoiceCostForPayload(categoryDefault = "UMLAGEFAEHIG") {
  const document: InvoiceDocument = {
    id: "doc-payload", organization_id: "org", cost_entry_id: null, storage_backend: "LOCAL_FS",
    original_filename: "Rechnung.pdf", mime_type: "application/pdf", content_byte_size: 100,
    content_sha256: "a".repeat(64), version: 1, supersedes_id: null, chain_root_id: "doc-payload",
    status: "active", released_at: null, released_by: null, retention_until: null, superseded_at: null,
    processing_status: "succeeded", processing_error_code: null,
    extraction_payload: {
      vendor_name: "Wasserwerk", invoice_date: "2026-06-30", document_number: "R-2026-1", gross_amount: "100.00",
      vat_amount: null, vat_rate: null, service_period_from: "2026-01-01", service_period_to: "2026-12-31",
      suggested_category_code: "WASSER", confidence: 0.9, field_confidences: {}, raw_text: "Wasserrechnung",
    },
  };
  const property: Property = { id: "property-weg", name: "WEG Haus", street: "Weg 1", zip_code: "10115", city: "Berlin", management_type: "WEG", fiscal_year_start_month: 1, mea_denominator: 1000, mea_scale_status: "CONFIRMED" };
  const category: CostCategory = { id: "cat-water", plan_version: 1, code: "WASSER", label: "Wasser", cost_group: "UMLAGEFAEHIG", tenant_apportionability_default: categoryDefault, owner_billing_relevant_default: true, owner_distribution_key_default: "MEA", tenant_distribution_key_default: null, reserve_relevant: false, legal_hint: null, sort_order: 1, is_active: true };
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/invoice-documents/doc-payload") return document as never;
    if (path.endsWith("/model-usage")) return { stages: [], total: null } as never;
    if (path === "/api/cost-categories") return [category] as never;
    if (path === "/api/properties") return [property] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [{
      id: "scope-weg", property_id: property.id, label: "WEG Bereich", scope_type: "WEG", valid_from: "2026-01-01", valid_to: null,
    }], next_cursor: null } as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  const create = vi.spyOn(endpoints, "createCostEntry").mockResolvedValue({ id: "cost-created" } as never);
  render(<MemoryRouter initialEntries={["/belege/doc-payload"]}><Routes>
    <Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} />
    <Route path="/kosten/:id" element={<p>Saved invoice cost</p>} />
  </Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Kostenposition erstellen" }));
  return create;
}

async function fillInvoiceCostForm() {
  chooseOption(screen.getByRole("combobox", { name: "Objekt *" }), "property-weg");
  await screen.findByRole("option", { hidden: true, name: "WEG Bereich · WEG · 01.01.2026 – offen" });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope-weg");
  chooseOption(screen.getByRole("combobox", { name: "Kategorie *" }), "cat-water");
  fireEvent.change(screen.getByLabelText("Rechnungsdatum *", { exact: true }), { target: { value: "2026-07-01" } });
  fireEvent.change(screen.getByLabelText("Leistungszeitraum von *", { exact: true }), { target: { value: "2026-01-01" } });
  fireEvent.change(screen.getByLabelText("Leistungszeitraum bis *", { exact: true }), { target: { value: "2026-12-31" } });
  fireEvent.change(screen.getByLabelText("Bruttobetrag *", { exact: true }), { target: { value: "240.00" } });
}

// Literal pairs: the stored code of each visible label, not derived from the mapping under test.
const apportionabilities = [
  ["Voll umlagefähig", "UMLAGEFAEHIG"],
  ["Teilweise umlagefähig", "TEILWEISE_PRUEFEN"],
  ["Nicht umlagefähig", "NICHT_UMLAGEFAEHIG"],
  ["Umlagefähig extern prüfen", "UMLAGEFAEHIG_EXTERN_PRUEFEN"],
  ["Gemischt prüfen", "GEMISCHT_PRUEFEN"],
  ["Manuell prüfen", "MANUELL_PRUEFEN"],
];

it("lists a stored code for every label of the vocabulary", () => {
  expect(apportionabilities.map(([label]) => label)).toEqual(Object.values(APPORTIONABILITY_LABELS));
});

it.each(apportionabilities)("submits canonical apportionability for the visible choice %s", async (label, canonical) => {
  const create = await openInvoiceCostForPayload("GEMISCHT_PRUEFEN");
  await fillInvoiceCostForm();
  const option = screen.getByRole("option", { hidden: true, name: label }) as HTMLOptionElement;
  chooseOption(screen.getByRole("combobox", { name: "Umlagefähigkeit *" }), option.value);
  fireEvent.click(screen.getByRole("button", { name: "Entwurf erstellen" }));
  await screen.findByText("Saved invoice cost");
  expect(create).toHaveBeenCalledTimes(1);
  expect(create.mock.calls[0][0]).toEqual({
    property_id: "property-weg", accounting_scope_id: "scope-weg", cost_category_id: "cat-water", cost_category_plan_version: 1,
    vendor_id: null, invoice_date: "2026-07-01", service_period_from: "2026-01-01", service_period_to: "2026-12-31",
    gross_amount: "240.00", vat_amount: null, vat_rate: null, document_number: "R-2026-1",
    owner_distribution_key: "MEA", tenant_distribution_key: null, tenant_apportionable: canonical,
    apportionable_tenant_amount: null, source: "PDF_IMPORT", status: "draft_extracted", source_document_id: "doc-payload",
  });
  expect(create.mock.calls[0][1]).toBeTruthy();
});

it.each(apportionabilities)("keeps the category default %s selected and submits it without manual apportionability changes", async (label, canonical) => {
  const create = await openInvoiceCostForPayload(canonical);
  const select = screen.getByRole("combobox", { name: "Umlagefähigkeit *" });
  expect.soft(select).toHaveTextContent(label);
  await fillInvoiceCostForm();
  expect.soft(select).toHaveTextContent(label);
  expect.soft(nativeSelect(select)).toHaveValue(canonical);
  fireEvent.click(screen.getByRole("button", { name: "Entwurf erstellen" }));
  await screen.findByText("Saved invoice cost");
  expect(create).toHaveBeenCalledTimes(1);
  expect(create.mock.calls[0][0]).toMatchObject({
    tenant_apportionable: canonical, cost_category_id: "cat-water", accounting_scope_id: "scope-weg",
    source: "PDF_IMPORT", status: "draft_extracted", source_document_id: "doc-payload",
  });
});

it.each([
  ["238,00", "19", "238.00", "19.00"], ["1.238,00", "19,5", "1238.00", "19.50"], ["238.00", "", "238.00", null],
])("sends the receipt's typed gross %s and rate %s as %s and %s", async (gross, rate, sentGross, sentRate) => {
  const create = await openInvoiceCostForPayload();
  expect(screen.getByLabelText("Bruttobetrag *", { exact: true })).toHaveValue("100,00");
  await fillInvoiceCostForm();
  fireEvent.change(screen.getByLabelText("Bruttobetrag *", { exact: true }), { target: { value: gross } });
  fireEvent.change(screen.getByLabelText("USt-Satz (%)"), { target: { value: rate } });
  fireEvent.click(screen.getByRole("button", { name: "Entwurf erstellen" }));
  await screen.findByText("Saved invoice cost");
  expect(create.mock.calls[0][0]).toMatchObject({ gross_amount: sentGross, vat_rate: sentRate, vat_amount: null });
});

it("keeps an invalid receipt amount, names its field in German and sends nothing", async () => {
  const create = await openInvoiceCostForPayload();
  await fillInvoiceCostForm();
  fireEvent.change(screen.getByLabelText("Bruttobetrag *", { exact: true }), { target: { value: "23x" } });
  fireEvent.click(screen.getByRole("button", { name: "Entwurf erstellen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bruttobetrag: Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
  expect(screen.getByLabelText("Bruttobetrag *", { exact: true })).toHaveValue("23x");
  expect(create).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Bruttobetrag *", { exact: true }), { target: { value: "238,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Entwurf erstellen" }));
  await screen.findByText("Saved invoice cost");
  expect(screen.queryByRole("alert")).toBeNull();
});


// ---- what the screen says when the model-assisted processing did not produce a proposal (issue #500) ----

function failedInvoice(status: string, code: string | null, over: object = {}): InvoiceDocument {
  return { id: "doc-out", organization_id: "org", cost_entry_id: null, storage_backend: "LOCAL_FS", original_filename: "Scan.pdf", mime_type: "application/pdf",
    content_byte_size: 100, content_sha256: "a".repeat(64), version: 1, supersedes_id: null, chain_root_id: "doc-out", status: "active", released_at: null,
    released_by: null, retention_until: null, superseded_at: null, processing_status: status, processing_error_code: code, extraction_payload: null, ...over };
}

function openInvoice(document: InvoiceDocument, usage: unknown = { stages: [], total: null }, categories: unknown[] = []) {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === `/api/invoice-documents/${document.id}`) return document as never;
    if (path === `/api/invoice-documents/${document.id}/model-usage`) return usage as never;
    if (path === "/api/cost-categories") return categories as never;
    if (path === "/api/properties") return [] as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  render(<MemoryRouter initialEntries={[`/belege/${document.id}`]}><Routes>
    <Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} />
  </Routes></MemoryRouter>);
}

it.each([
  ["unavailable", "ai_import_disabled", /nicht eingerichtet.*nichts \(mehr\) an einen KI-Anbieter übermittelt.*Verbrauch der KI-Verarbeitung.*Original bleibt erhalten/s],
  ["unavailable", "ai_invoice_confirmation_missing", /noch nicht bestätigt.*Rechnungen an den KI-Anbieter/s],
  ["unavailable", "ai_settings_changed", /Einstellungen.*geändert.*nichts \(mehr\) an einen KI-Anbieter übermittelt.*Verbrauch der KI-Verarbeitung.*nichts übernommen.*aktuellen Einstellungen.*erneut Kosten/s],
  ["unavailable", "organization_ai_budget_exceeded", /monatliche KI-Budget.*ausgeschöpft.*Verbrauch der KI-Verarbeitung/s],
  ["failed", "model_reading_failed", /Dokumente einlesen.*nichts übernommen.*erneut Kosten/s],
  ["failed", "model_extraction_failed", /Informationen extrahieren.*nichts übernommen.*erneut Kosten/s],
  ["failed", "provider_unreachable", /Anbieter.*nicht erreicht werden.*nicht gesendet.*keine Kosten.*nichts übernommen.*erneut starten/s],
  ["canceled", "source_no_longer_editable", /freigegeben oder durch eine neue Version ersetzt/],
  ["timeout", "worker_lease_expired", /unterbrochen/],
])("explains %s / %s on the invoice, keeps the original downloadable and shows no code", async (status, code, expected) => {
  openInvoice(failedInvoice(status, code));
  const text = await screen.findByText(expected);
  expect(text).toBeVisible();
  expect(document.body).not.toHaveTextContent(code);
  expect(screen.getByText("Dokument ansehen")).toHaveAttribute("href", "/api/invoice-documents/doc-out/content");
  expect(screen.queryByText(/Extrahierte Felder/)).not.toBeInTheDocument();
});

it("shows no usage card for an attempt whose requests never left the host, and offers to start again", async () => {
  openInvoice(failedInvoice("failed", "provider_unreachable"));
  await screen.findByText(/nicht erreicht werden/);
  expect(screen.queryByRole("heading", { name: "Verbrauch der KI-Verarbeitung" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Verarbeitung erneut starten" })).toBeVisible();
});

it("offers to start again after a cancellation caused by a lost permission, and not after a replaced original", async () => {
  openInvoice(failedInvoice("canceled", "scope_permission_changed"));
  expect(await screen.findByRole("button", { name: "Verarbeitung erneut starten" })).toBeVisible();
  cleanup();
  openInvoice(failedInvoice("canceled", "source_no_longer_editable", { status: "superseded" }));
  await screen.findByText(/durch eine neue Version ersetzt/);
  expect(screen.queryByRole("button", { name: "Verarbeitung erneut starten" })).not.toBeInTheDocument();
});

it("offers to start again after the AI settings were changed during the processing", async () => {
  openInvoice(failedInvoice("unavailable", "ai_settings_changed"));
  expect(await screen.findByRole("button", { name: "Verarbeitung erneut starten" })).toBeVisible();
});

it("shows the processing status under the title, not above it, below the arrow link back to the list", async () => {
  openInvoice(failedInvoice("queued", null));
  const title = await screen.findByRole("heading", { level: 1 });
  expect(title.compareDocumentPosition(screen.getByRole("status")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByRole("link", { name: "← Alle Belege" }).compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

const stored = (over: object = {}) => ({ id: "doc-1", chain_root_id: "doc-1", status: "active", released_at: null, cost_entry_id: null, version: 1,
  content_byte_size: 100, content_sha256: "a".repeat(64), original_filename: "rechnung.pdf", mime_type: "application/pdf", processing_status: "succeeded",
  processing_error_code: null, extraction_payload: null, ...over });
const openStored = () => render(<MemoryRouter initialEntries={["/belege/doc-1"]}><Routes>
  <Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} />
</Routes></MemoryRouter>);

it("reports a failed integrity check as an alert directly under the buttons, not as a line above the first card", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/verify")) return json({ detail: "Prüfung nicht möglich." }, 409);
    if (url.endsWith("/model-usage")) return json({ stages: [], total: null });
    if (url === "/api/cost-categories" || url === "/api/properties") return json([]);
    return json(stored());
  }));
  openStored();
  const check = await screen.findByRole("button", { name: "Integrität prüfen" });
  fireEvent.click(check);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Prüfung nicht möglich.");
  expect(check.closest(".actions")!.nextElementSibling).toBe(alert);
});

it("reports a failed retry under the status and the retry button", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") return json({ detail: "Nicht möglich." }, 500);
    if (url.endsWith("/model-usage")) return json({ stages: [], total: null });
    if (url === "/api/cost-categories" || url === "/api/properties") return json([]);
    return json(stored({ processing_status: "failed", processing_error_code: "ocr_timeout" }));
  }));
  openStored();
  const retry = await screen.findByRole("button", { name: "Verarbeitung erneut starten" });
  fireEvent.click(retry);
  const alert = await screen.findByRole("alert");
  expect(retry.nextElementSibling).toBe(alert);
});

it("keeps the way back and the title around a receipt that cannot be loaded", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Derzeit nicht verfügbar." }, 503)));
  openStored();
  expect(await screen.findByRole("button", { name: "Erneut laden" })).toBeVisible();
  expect(screen.getByRole("link", { name: "← Alle Belege" })).toHaveAttribute("href", "/belege");
  expect(screen.getByRole("heading", { level: 1, name: "Beleg" })).toBeVisible();
});

it("says nothing about a problem while the invoice waits and reports nothing as done", async () => {
  openInvoice(failedInvoice("queued", null));
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("wartet auf Verarbeitung"));
  expect(screen.queryByText(/Original bleibt erhalten/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Verbrauch der KI-Verarbeitung/)).not.toBeInTheDocument();
});

it("shows the usage of a failed attempt on the invoice", async () => {
  openInvoice(failedInvoice("failed", "model_extraction_failed"), {
    stages: [{ stage: "READING", model: "gpt-5.4-mini", calls: 1, usage_status: "REPORTED", reported_input_tokens: 1000, reported_output_tokens: 200, input_tokens: 1000, output_tokens: 200, estimated_cost_usd: "0.00165" }],
    total: { usage_status: "REPORTED", reported_input_tokens: 1000, reported_output_tokens: 200, input_tokens: 1000, output_tokens: 200, estimated_cost_usd: "0.00165" },
  });
  expect(await screen.findByRole("heading", { name: "Verbrauch der KI-Verarbeitung" })).toBeVisible();
  expect(screen.getAllByText("0,00165 USD").length).toBe(2);
});

it("explains with its own sentence when starting again is refused, not with the server's message", async () => {
  openInvoice(failedInvoice("failed", "model_result_invalid"));
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, "Die Verarbeitung wurde bereits so oft wie möglich versucht. Bitte prüfen Sie das Original von Hand."));
  fireEvent.click(await screen.findByRole("button", { name: "Verarbeitung erneut starten" }));
  expect(await screen.findByText(/schon dreimal versucht/)).toBeVisible();
  expect(document.body).not.toHaveTextContent("so oft wie möglich");
});

it("shows no extracted fields for the empty stub of an upload, and the fields of a proposal an attempt made", async () => {
  const stub = { vendor_name: null, invoice_date: null, document_number: null, gross_amount: null, vat_amount: null, vat_rate: null,
    service_period_from: null, service_period_to: null, suggested_category_code: null, confidence: 0, field_confidences: {}, raw_text: null, is_einvoice: false, source_format: null };
  openInvoice(failedInvoice("unavailable", "ai_import_disabled", { extraction_payload: stub }));
  await screen.findByText(/nicht eingerichtet/);
  expect(screen.queryByText("Extrahierte Felder")).not.toBeInTheDocument();
  expect(screen.queryByText("nicht erkannt")).not.toBeInTheDocument();
  cleanup();
  openInvoice(failedInvoice("needs_review", "missing_fields", { extraction_payload: { ...stub, attempt_id: "attempt-1", vendor_name: "Mustermann Versicherungen AG" } }));
  expect(await screen.findByText("Extrahierte Felder")).toBeVisible();
});

/** The row of the card „Extrahierte Felder“ with this label: its term and its value. */
const fieldRow = async (label: string) => (await screen.findByText(label, { selector: "th" })).closest("tr")!;
const fieldValue = async (label: string) => (await fieldRow(label)).querySelector("td")!.textContent;

const proposalFields = { vendor_name: "Musterversicherung AG", invoice_date: "2026-01-15", document_number: "RE-2026-0042", gross_amount: "312.00",
  vat_amount: null, vat_rate: null, service_period_from: "2026-01-01", service_period_to: "2026-12-31", suggested_category_code: null,
  confidence: 0.84, raw_text: "Rechnung", is_einvoice: false, source_format: null, attempt_id: "attempt-1" };

it("shows the issuer's IBAN grouped in blocks of four, with the certainty of the model, for review", async () => {
  openInvoice(failedInvoice("succeeded", null, { extraction_payload: { ...proposalFields, vendor_iban: "DE02120300000000202051", field_confidences: { gross_amount: 0.98, vendor_iban: 0.9 } } }));
  const row = await fieldRow("IBAN des Rechnungsstellers");
  expect(row).toHaveTextContent("DE02 1203 0000 0000 2020 51");
  expect(row).toHaveTextContent("(90 %)");
});

it.each([
  ["a proposal that states none", { vendor_iban: null, field_confidences: { vendor_iban: 0 } }],
  ["a proposal stored before the field existed", { field_confidences: {} }],
])("says that the IBAN is not recognised for %s, as it does for every other field", async (_name, extra) => {
  openInvoice(failedInvoice("succeeded", null, { extraction_payload: { ...proposalFields, ...extra } }));
  const row = await fieldRow("IBAN des Rechnungsstellers");
  expect(row).toHaveTextContent("nicht erkannt");
  expect(row).not.toHaveTextContent("%");
});

it("shows the IBAN of a structured invoice with the certainty of its parser", async () => {
  openInvoice(failedInvoice("succeeded", null, { extraction_payload: { ...proposalFields, is_einvoice: true, source_format: "XRECHNUNG_UBL",
    vendor_iban: "DE02120300000000202051", field_confidences: { vendor_iban: 0.99 } } }));
  const row = await fieldRow("IBAN des Rechnungsstellers");
  expect(row).toHaveTextContent("DE02 1203 0000 0000 2020 51");
  expect(row).toHaveTextContent("(99 %)");
});

const insurance = { id: "cat-ins", plan_version: 1, code: "GEBAEUDEVERSICHERUNG", label: "Gebaeudeversicherung", cost_group: "UMLAGEFAEHIG", tenant_apportionability_default: "UMLAGEFAEHIG",
  owner_billing_relevant_default: true, owner_distribution_key_default: "MEA", tenant_distribution_key_default: "WOHNFLAECHE", reserve_relevant: false, legal_hint: null, sort_order: 130, is_active: true };

it("shows the proposal in the display formats of the project, not as stored: dates, amounts, rate and the label of the category", async () => {
  openInvoice(failedInvoice("succeeded", null, { extraction_payload: { ...proposalFields, vat_amount: "49.82", vat_rate: "19.00", suggested_category_code: "GEBAEUDEVERSICHERUNG",
    service_period_to: "2026-12-31", field_confidences: {} } }), undefined, [insurance]);
  expect(await fieldValue("Lieferant")).toBe("Musterversicherung AG");
  expect(await fieldValue("Rechnungsdatum")).toBe("15.01.2026");
  expect(await fieldValue("Belegnummer")).toBe("RE-2026-0042");
  expect(await fieldValue("Bruttobetrag")).toBe("312,00 €");
  expect(await fieldValue("USt-Betrag")).toBe("49,82 €");
  expect(await fieldValue("USt-Satz")).toBe("19,00 %");
  expect(await fieldValue("Leistungszeitraum von")).toBe("01.01.2026");
  expect(await fieldValue("Leistungszeitraum bis")).toBe("31.12.2026");
  expect(await fieldValue("Kategorievorschlag")).toBe("Gebaeudeversicherung");
});

it("keeps the certainty of a formatted value beside it", async () => {
  openInvoice(failedInvoice("succeeded", null, { extraction_payload: { ...proposalFields, field_confidences: { gross_amount: 0.98, invoice_date: 0.97 } } }));
  expect(await fieldValue("Bruttobetrag")).toBe("312,00 € (98 %)");
  expect(await fieldValue("Rechnungsdatum")).toBe("15.01.2026 (97 %)");
});

it("shows what an older proposal stored as stored, never as an invalid date or NaN", async () => {
  openInvoice(failedInvoice("succeeded", null, { extraction_payload: { ...proposalFields, invoice_date: "15.01.2026", gross_amount: "312,00 EUR", vat_amount: "n/a",
    vat_rate: "19 Prozent", service_period_from: "nach Vereinbarung", service_period_to: "", suggested_category_code: "UNBEKANNT", field_confidences: {} } }), undefined, [insurance]);
  expect(await fieldValue("Rechnungsdatum")).toBe("15.01.2026");
  expect(await fieldValue("Bruttobetrag")).toBe("312,00 EUR");
  expect(await fieldValue("USt-Betrag")).toBe("n/a");
  expect(await fieldValue("USt-Satz")).toBe("19 Prozent");
  expect(await fieldValue("Leistungszeitraum von")).toBe("nach Vereinbarung");
  expect(await fieldValue("Leistungszeitraum bis")).toBe("");
  expect(await fieldValue("Kategorievorschlag")).toBe("Unbekannte Kostenart");
  expect(document.body).not.toHaveTextContent(/Invalid Date|NaN|undefined/);
});

it("says that nothing was recognised in the row of every field the proposal leaves empty", async () => {
  openInvoice(failedInvoice("needs_review", "missing_fields", { extraction_payload: { ...proposalFields, vendor_name: null, invoice_date: null, document_number: null, gross_amount: null,
    service_period_from: null, service_period_to: null, vendor_iban: null, field_confidences: {} } }));
  for (const label of ["Lieferant", "Rechnungsdatum", "Belegnummer", "Bruttobetrag", "USt-Betrag", "USt-Satz", "Leistungszeitraum von", "Leistungszeitraum bis", "Kategorievorschlag", "IBAN des Rechnungsstellers"])
    expect(await fieldValue(label)).toBe("nicht erkannt");
});


// ---- a new version of the receipt of a cost item (issue #436) ----

const receiptOf = (costId: string | null, over: object = {}): InvoiceDocument =>
  failedInvoice("succeeded", null, { id: "doc-1", chain_root_id: "doc-1", cost_entry_id: costId, released_at: costId ? "2026-03-01T10:00:00Z" : null, ...over });
const costItem = (status: string, over: object = {}) => ({ id: "cost-1", status, gross_amount: "238.00", superseded_by_id: null, ...over });
const refusal = { detail: { code: "cost_correction_required", message: "Die Kostenposition ist bestätigt und unveränderbar. Bitte zuerst eine Korrektur der Kostenposition erstellen." } };

/**
 * The receipt page of `doc-1`; `cost` is what the API answers for its cost item (null: the item cannot be read), `corrections`
 * the items after it in the chain (an item that is not listed cannot be read), `receipts` the receipt versions that hang on
 * a cost item by its id (an item that is not listed has none); the uploads and the requests are recorded. `outage` leaves
 * the read of the cost items or of the receipts unanswered (`pending`) or fails it (`failed`).
 */
function openReceipt(document: InvoiceDocument, cost: object | null, answer: (form: FormData) => Response = () => json(receiptOf("cost-2", { id: "doc-2", version: 2 }), 201), corrections: object[] = [],
  receipts: Record<string, InvoiceDocument[]> = {}, outage: { chain?: "pending" | "failed"; receipts?: "pending" | "failed" } = {}) {
  const unanswered = () => new Promise<Response>(() => {});
  const uploads: FormData[] = [];
  const requested: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    requested.push(url);
    if (url === "/api/invoice-documents/doc-1/version") { uploads.push(init!.body as FormData); return answer(init!.body as FormData); }
    if (url === "/api/invoice-documents/doc-1") return json(document);
    if (url.startsWith("/api/invoice-documents?cost_entry_id=")) {
      if (outage.receipts === "pending") return unanswered();
      return outage.receipts === "failed" ? json({ detail: "Internal error" }, 500) : json(receipts[url.slice(url.indexOf("=") + 1)] ?? []);
    }
    if (url.endsWith("/model-usage")) return json({ stages: [], total: null });
    if (url === "/api/cost-categories" || url === "/api/properties") return json([]);
    if (url.startsWith("/api/cost-entries/")) {
      if (outage.chain === "pending") return unanswered();
      if (outage.chain === "failed") return json({ detail: "Internal error" }, 500);
      const item = [cost, ...corrections].find((candidate) => candidate && `/api/cost-entries/${(candidate as { id: string }).id}` === url);
      return item ? json(item) : json({ detail: "Kostenposition nicht gefunden." }, 404);
    }
    throw new Error(`Unexpected request ${url}`);
  }));
  render(<MemoryRouter initialEntries={["/belege/doc-1"]}><Routes>
    <Route path="/belege/doc-2" element={<p>Zweite Version geöffnet</p>} />
    <Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} />
  </Routes></MemoryRouter>);
  return { uploads, requested };
}

const versionCard = async () => (await screen.findByRole("heading", { name: "Neue Version hochladen" })).closest(".card") as HTMLElement;
const chooseVersion = () => fireEvent.change(screen.getByLabelText("Datei der neuen Version"), { target: { files: [new File(["v2"], "v2.pdf", { type: "application/pdf" })] } });

it("says in German that a correction is needed first and offers no upload for the receipt of a confirmed cost item without one", async () => {
  const { uploads } = openReceipt(receiptOf("cost-1"), costItem("confirmed"));
  const card = await versionCard();
  expect(await within(card).findByText(/bestätigt und unveränderbar.*Korrektur.*erstellt werden/s)).toBeVisible();
  expect(within(card).getByRole("link", { name: "Korrektur der Kostenposition erstellen" })).toHaveAttribute("href", "/kosten/cost-1");
  expect(within(card).queryByRole("button", { name: "Version erstellen" })).not.toBeInTheDocument();
  expect(within(card).queryByLabelText("Datei der neuen Version")).not.toBeInTheDocument();
  expect(uploads).toHaveLength(0);
});

it("uploads the new version to the correction of a confirmed cost item and opens it", async () => {
  const { uploads } = openReceipt(receiptOf("cost-1"), costItem("confirmed", { superseded_by_id: "cost-2" }), undefined, [costItem("needs_review", { id: "cost-2" })]);
  const card = await versionCard();
  expect(await within(card).findByText(/an die Korrektur der Kostenposition angehängt/)).toBeVisible();
  expect(within(card).getByRole("link", { name: "Zur Korrektur der Kostenposition" })).toHaveAttribute("href", "/kosten/cost-2");
  chooseVersion();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await screen.findByText("Zweite Version geöffnet");
  expect(uploads).toHaveLength(1);
  expect(uploads[0].get("cost_entry_id")).toBe("cost-2");
  expect((uploads[0].get("file") as File).name).toBe("v2.pdf");
});

it.each([
  ["a cost item that is not confirmed", receiptOf("cost-1", { released_at: null }), costItem("needs_review"), true],
  ["no cost item", receiptOf(null), null, false],
  ["a cost item that cannot be read", receiptOf("cost-1"), null, true],
])("uploads a new version without a target for %s", async (_name, document, cost, readsCost) => {
  const { uploads, requested } = openReceipt(document, cost);
  const card = await versionCard();
  await waitFor(() => expect(requested.includes("/api/cost-entries/cost-1")).toBe(readsCost));
  // The form is there once the cost item is known to need no target.
  await within(card).findByLabelText("Datei der neuen Version");
  expect(within(card).queryByText(/Korrektur/)).not.toBeInTheDocument();
  chooseVersion();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await screen.findByText("Zweite Version geöffnet");
  expect(uploads[0].has("cost_entry_id")).toBe(false);
});

it("shows the refusal of an upload next to the form, in German, and keeps the chosen file", async () => {
  openReceipt(receiptOf(null), null, () => json(refusal, 409));
  const card = await versionCard();
  chooseVersion();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  const alert = await within(card).findByRole("alert");
  expect(alert).toHaveTextContent(refusal.detail.message);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect((screen.getByLabelText("Datei der neuen Version") as HTMLInputElement).files?.[0]?.name).toBe("v2.pdf");
});

// ---- the receipt follows the chain of corrections to its open end (issue #947) ----

const chain = (...states: string[]) => states.map((status, index) => costItem(status, { id: `cost-${index + 1}`, superseded_by_id: index + 1 < states.length ? `cost-${index + 2}` : null }));

it("says that the last correction is confirmed and another one is needed first, and offers no upload", async () => {
  const [first, ...later] = chain("confirmed", "confirmed");
  const { uploads, requested } = openReceipt(receiptOf("cost-1"), first, undefined, later);
  const card = await versionCard();
  expect(await within(card).findByText(/Die letzte Korrektur der Kostenposition dieses Belegs ist bestätigt und unveränderbar.*weitere Korrektur erstellt werden/s)).toBeVisible();
  expect(within(card).getByRole("link", { name: "Weitere Korrektur der Kostenposition erstellen" })).toHaveAttribute("href", "/kosten/cost-2");
  expect(within(card).queryByRole("button", { name: "Version erstellen" })).not.toBeInTheDocument();
  expect(within(card).queryByLabelText("Datei der neuen Version")).not.toBeInTheDocument();
  // Each item of the chain is read once.
  expect(requested.filter((url) => url.startsWith("/api/cost-entries/"))).toEqual(["/api/cost-entries/cost-1", "/api/cost-entries/cost-2"]);
  expect(uploads).toHaveLength(0);
});

it("uploads the new version to the open correction after a confirmed one", async () => {
  const [first, ...later] = chain("confirmed", "confirmed", "needs_review");
  const { uploads } = openReceipt(receiptOf("cost-1"), first, undefined, later);
  const card = await versionCard();
  expect(await within(card).findByText(/an die letzte Korrektur der Kostenposition angehängt/)).toBeVisible();
  expect(within(card).getByRole("link", { name: "Zur letzten Korrektur der Kostenposition" })).toHaveAttribute("href", "/kosten/cost-3");
  chooseVersion();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await screen.findByText("Zweite Version geöffnet");
  expect(uploads).toHaveLength(1);
  expect(uploads[0].get("cost_entry_id")).toBe("cost-3");
});

it("keeps the plain form when a correction of the chain cannot be read", async () => {
  const [first] = chain("confirmed", "confirmed", "needs_review");
  const { uploads } = openReceipt(receiptOf("cost-1"), first);
  const card = await versionCard();
  await within(card).findByLabelText("Datei der neuen Version");
  chooseVersion();
  expect(within(card).queryByText(/Korrektur/)).not.toBeInTheDocument();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await screen.findByText("Zweite Version geöffnet");
  expect(uploads[0].has("cost_entry_id")).toBe(false);
});

// ---- the card says what is true in every state of the chain, and a version that was replaced takes no upload (issue #947) ----

const otherReceipt = (costId: string, over: object = {}) => receiptOf(costId, { id: "doc-9", chain_root_id: "doc-9", original_filename: "anderer-beleg.pdf", ...over });

it.each([
  ["a rejected correction", ["confirmed", "rejected"], "cost-2"],
  ["a confirmed and a rejected correction", ["confirmed", "confirmed", "rejected"], "cost-3"],
])("says that the last correction was rejected and a new one is needed first, and offers no upload, for %s", async (_name, states, last) => {
  const [first, ...later] = chain(...states);
  const { uploads } = openReceipt(receiptOf("cost-1"), first, undefined, later);
  const card = await versionCard();
  expect(await within(card).findByText(/Die letzte Korrektur der Kostenposition dieses Belegs wurde verworfen.*neue Korrektur erstellt werden/s)).toBeVisible();
  expect(within(card).getByRole("link", { name: "Neue Korrektur der Kostenposition erstellen" })).toHaveAttribute("href", `/kosten/${last}`);
  expect(within(card).queryByText(/wird an die/)).not.toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Version erstellen" })).not.toBeInTheDocument();
  expect(within(card).queryByLabelText("Datei der neuen Version")).not.toBeInTheDocument();
  expect(uploads).toHaveLength(0);
});

it("uploads the new version to the correction that follows a rejected one", async () => {
  const [first, ...later] = chain("confirmed", "rejected", "needs_review");
  const { uploads } = openReceipt(receiptOf("cost-1"), first, undefined, later);
  const card = await versionCard();
  expect(await within(card).findByText(/an die letzte Korrektur der Kostenposition angehängt/)).toBeVisible();
  chooseVersion();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await screen.findByText("Zweite Version geöffnet");
  expect(uploads[0].get("cost_entry_id")).toBe("cost-3");
});

it.each([
  ["one correction", ["confirmed", "needs_review"], "cost-2", /An der Korrektur der Kostenposition hängt bereits ein anderer Beleg/],
  ["two corrections", ["confirmed", "confirmed", "needs_review"], "cost-3", /An der letzten Korrektur der Kostenposition hängt bereits ein anderer Beleg/],
])("says that the open correction has a receipt of its own and offers no upload, for %s", async (_name, states, last, sentence) => {
  const [first, ...later] = chain(...states);
  const { uploads } = openReceipt(receiptOf("cost-1"), first, undefined, later, { [last]: [otherReceipt(last)] });
  const card = await versionCard();
  expect(await within(card).findByText(sentence)).toBeVisible();
  expect(within(card).getByRole("link", { name: "Zum anderen Beleg" })).toHaveAttribute("href", "/belege/doc-9");
  expect(within(card).queryByText(/wird an die/)).not.toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Version erstellen" })).not.toBeInTheDocument();
  expect(within(card).queryByLabelText("Datei der neuen Version")).not.toBeInTheDocument();
  expect(uploads).toHaveLength(0);
});

it("keeps the upload for an open correction whose only receipts are replaced versions", async () => {
  const [first, ...later] = chain("confirmed", "needs_review");
  const { uploads } = openReceipt(receiptOf("cost-1"), first, undefined, later, { "cost-2": [otherReceipt("cost-2", { status: "superseded" })] });
  const card = await versionCard();
  expect(await within(card).findByText(/an die Korrektur der Kostenposition angehängt/)).toBeVisible();
  chooseVersion();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await screen.findByText("Zweite Version geöffnet");
  expect(uploads[0].get("cost_entry_id")).toBe("cost-2");
});

it("offers no upload on a version that was replaced and links the current version, wherever it hangs", async () => {
  const [first, ...later] = chain("confirmed", "needs_review");
  const replaced = receiptOf("cost-1", { status: "superseded", superseded_at: "2026-04-01T10:00:00Z" });
  const { uploads, requested } = openReceipt(replaced, first, undefined, later, { "cost-1": [replaced], "cost-2": [receiptOf("cost-2", { id: "doc-2", version: 2, chain_root_id: "doc-1" }), otherReceipt("cost-2", { status: "superseded" })] });
  const card = await versionCard();
  expect(await within(card).findByText(/Diese Version des Belegs wurde ersetzt/)).toBeVisible();
  expect(await within(card).findByRole("link", { name: "Zur aktuellen Version" })).toHaveAttribute("href", "/belege/doc-2");
  expect(within(card).queryByText(/wird an die|bestätigt und unveränderbar/)).not.toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Version erstellen" })).not.toBeInTheDocument();
  expect(within(card).queryByLabelText("Datei der neuen Version")).not.toBeInTheDocument();
  expect(requested.filter((url) => url.startsWith("/api/invoice-documents?"))).toEqual(["/api/invoice-documents?cost_entry_id=cost-1", "/api/invoice-documents?cost_entry_id=cost-2"]);
  expect(uploads).toHaveLength(0);
});

it("offers no upload on a replaced version whose current version cannot be found, and names no link", async () => {
  openReceipt(receiptOf("cost-1", { status: "superseded" }), null);
  const card = await versionCard();
  expect(await within(card).findByText(/Diese Version des Belegs wurde ersetzt/)).toBeVisible();
  expect(within(card).queryByRole("link")).not.toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Version erstellen" })).not.toBeInTheDocument();
  expect(within(card).queryByLabelText("Datei der neuen Version")).not.toBeInTheDocument();
});

it("asks for a file when none is chosen, sends nothing, and drops the request once a file is chosen", async () => {
  const { uploads } = openReceipt(receiptOf(null), null);
  const card = await versionCard();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  expect(await within(card).findByRole("alert")).toHaveTextContent("Bitte zuerst die Datei der neuen Version auswählen.");
  expect(within(card).getByRole("button", { name: "Version erstellen" })).toBeEnabled();
  expect(uploads).toHaveLength(0);
  chooseVersion();
  expect(within(card).queryByRole("alert")).not.toBeInTheDocument();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await screen.findByText("Zweite Version geöffnet");
  expect(uploads).toHaveLength(1);
});

// ---- the card promises nothing before the state is known, and offers no form for a rejected cost item (issue #947, review round 1) ----

const noPromise = (card: HTMLElement) => {
  expect(within(card).queryByText(/wird an die|bestätigt und unveränderbar|hängt bereits/)).not.toBeInTheDocument();
  expect(within(card).queryByRole("link")).not.toBeInTheDocument();
};
const noForm = (card: HTMLElement) => {
  expect(within(card).queryByRole("button", { name: "Version erstellen" })).not.toBeInTheDocument();
  expect(within(card).queryByLabelText("Datei der neuen Version")).not.toBeInTheDocument();
};
const unreadable = "Der Stand der Kostenposition dieses Belegs konnte nicht geladen werden. Bitte die Seite neu laden. Beim Hochladen prüft das System, ob und wo die neue Version angehängt werden kann, und nennt andernfalls den Grund.";

it.each([
  ["the cost items", { chain: "pending" as const }, undefined],
  ["the receipts on the open correction", { receipts: "pending" as const }, chain("confirmed", "needs_review")],
])("shows no form and promises no target while %s are being read", async (_name, outage, states) => {
  const [first, ...later] = states ?? chain("confirmed");
  const { uploads, requested } = openReceipt(receiptOf("cost-1"), first, undefined, later, {}, outage);
  const card = await versionCard();
  // The read in question has been asked for and stays unanswered.
  await waitFor(() => expect(requested).toContain("chain" in outage ? "/api/cost-entries/cost-1" : "/api/invoice-documents?cost_entry_id=cost-2"));
  noPromise(card);
  noForm(card);
  expect(await within(card).findByRole("status")).toHaveTextContent("Lade…");
  expect(within(card).queryByRole("alert")).not.toBeInTheDocument();
  expect(uploads).toHaveLength(0);
});

it("says that the cost items cannot be read, promises no target and leaves the refusal to the API", async () => {
  const { uploads } = openReceipt(receiptOf("cost-1"), costItem("confirmed"), () => json(refusal, 409), [], {}, { chain: "failed" });
  const card = await versionCard();
  expect(await within(card).findByRole("alert")).toHaveTextContent(unreadable);
  noPromise(card);
  chooseVersion();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await waitFor(() => expect(within(card).getAllByRole("alert")).toHaveLength(2));
  expect(within(card).getAllByRole("alert")[1]).toHaveTextContent(refusal.detail.message);
  expect(uploads[0].has("cost_entry_id")).toBe(false);
});

it("says that the receipts on the open correction cannot be read, promises no target and leaves the refusal to the API", async () => {
  const [first, ...later] = chain("confirmed", "needs_review");
  const active = { detail: { code: "cost_has_active_source", message: "An der Kostenposition hängt bereits ein Beleg. Eine neue Version kann nur an eine Kostenposition ohne Beleg angehängt werden." } };
  const { uploads } = openReceipt(receiptOf("cost-1"), first, () => json(active, 409), later, { "cost-2": [otherReceipt("cost-2")] }, { receipts: "failed" });
  const card = await versionCard();
  expect(await within(card).findByRole("alert")).toHaveTextContent(unreadable);
  noPromise(card);
  chooseVersion();
  fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
  await waitFor(() => expect(within(card).getAllByRole("alert")).toHaveLength(2));
  expect(within(card).getAllByRole("alert")[1]).toHaveTextContent(active.detail.message);
  expect(uploads[0].get("cost_entry_id")).toBe("cost-2");
});

it("says that a rejected cost item that was never confirmed takes no new version, and what to do instead", async () => {
  const { uploads, requested } = openReceipt(receiptOf("cost-1", { released_at: null }), costItem("rejected"));
  const card = await versionCard();
  expect(await within(card).findByText(/Die Kostenposition dieses Belegs wurde verworfen und wird nicht gezählt\. Eine neue Version des Belegs lässt sich daran nicht anhängen\..*erneut hochgeladen/s)).toBeVisible();
  expect(within(card).getByRole("link", { name: "Zu den Belegen" })).toHaveAttribute("href", "/belege");
  expect(within(card).queryByText(/Korrektur|wird an die/)).not.toBeInTheDocument();
  noForm(card);
  expect(requested.filter((url) => url.startsWith("/api/invoice-documents?"))).toEqual([]);
  expect(uploads).toHaveLength(0);
});

// ---- the guard of the class "the card offers a form the API refuses" (issue #947, review round 2) ----
//
// One table for every chain the backend can produce. The chain is what the page reads: the receipt's own cost item and, following
// `superseded_by_id`, its corrections; the receipt hangs on the first item, the API walks to the last one (`_correction_end`).
// A chain is possible when (backend/app/services/cost_entry_service.py):
//   - only its LAST item is open: a pointer is set only on a confirmed or rejected tail (`_correction_anchor` refuses
//     `cost_correction_open`), and confirmed and rejected are final (`ALLOWED_TRANSITIONS`);
//   - a rejected item with a successor has a confirmed item before it (`_correction_anchor` walks the predecessors until it finds
//     one). The page reads forward only, so for a rejected FIRST item that confirmed item is hidden: its `counted_entry_id` is
//     then set (here "cost-0", which the page must never read). A rejected first item without a successor is either such a
//     correction or an item that was never confirmed (`counted_entry_id` null: the only chain without a confirmed item).
// Impossible, hence not enumerated (18 of the 39 chains of length 1 to 3): every chain with an open item before its last one.
// Another active receipt on the end exists only where the end is not the receipt's own item (at most one active receipt per cost item).

type Kind = "open" | "confirmed" | "rejected";
const KINDS: Kind[] = ["open", "confirmed", "rejected"];
const chainsOfLength = (length: number): Kind[][] => length === 0 ? [[]] : chainsOfLength(length - 1).flatMap((rest) => KINDS.map((kind) => [...rest, kind]));
const possibleChains = [1, 2, 3].flatMap(chainsOfLength).filter((shape) => shape.slice(0, -1).every((kind) => kind !== "open"));
const countedOf = (shape: Kind[]): (string | null)[] => {
  const lastConfirmed = shape.lastIndexOf("confirmed");
  if (lastConfirmed >= 0) return [`cost-${lastConfirmed + 1}`];
  if (shape[0] === "rejected") return shape.length === 1 ? [null, "cost-0"] : ["cost-0"];
  return [null];
};
const guardCases = possibleChains.flatMap((shape) => countedOf(shape).flatMap((counted) =>
  (shape.length > 1 ? [false, true] : [false]).map((taken) => ({ shape, counted, taken }))));
const nameOf = ({ shape, counted, taken }: (typeof guardCases)[number]) =>
  `[${shape.join(", ")}]${counted === null ? ", counts nowhere" : counted === "cost-0" ? ", corrects a confirmed item" : ""}${taken ? ", another receipt on the end" : ""}`;

/** What `InvoiceDocumentService.create_new_version` answers for the upload of a target (null: none), written from its rules, not from the page. */
function apiAnswer(shape: Kind[], taken: boolean, target: string | null): string {
  const end = shape.length;
  // The end of the chain that starts at the receipt's cost item decides first: confirmed and rejected refuse whatever the target is.
  if (shape[end - 1] === "confirmed") return "cost_correction_required";
  if (shape[end - 1] === "rejected") return "cost_correction_rejected";
  // An open end takes exactly itself as target; without a target the receipt's own item (cost-1) is meant.
  if ((target ?? "cost-1") !== `cost-${end}`) return "receipt_destination_mismatch";
  // Another active receipt on an end that is not the receipt's own item blocks it.
  return taken && end > 1 ? "cost_has_active_source" : "accepted";
}

/** The card the API's answer calls for: form and target, the key sentence, the link. */
function cardFor({ shape, counted }: (typeof guardCases)[number]) {
  const end = shape.length;
  const id = `cost-${end}`;
  const last = shape[end - 1];
  const stays = shape[0] === "confirmed" ? "bestätigten" : "verworfenen";
  if (last === "confirmed") return end === 1
    ? { form: false, target: null, text: /Zuerst muss für die Kostenposition eine Korrektur erstellt werden/, link: ["Korrektur der Kostenposition erstellen", `/kosten/${id}`] }
    : { form: false, target: null, text: /Die letzte Korrektur der Kostenposition dieses Belegs ist bestätigt und unveränderbar \(GoBD\)\. Zuerst muss für diese Korrektur eine weitere Korrektur erstellt werden/, link: ["Weitere Korrektur der Kostenposition erstellen", `/kosten/${id}`] };
  if (last === "rejected") return counted === null
    ? { form: false, target: null, text: /Die Kostenposition dieses Belegs wurde verworfen und wird nicht gezählt\./, link: ["Zu den Belegen", "/belege"] }
    : { form: false, target: null, link: ["Neue Korrektur der Kostenposition erstellen", `/kosten/${id}`],
        text: end === 1 ? /Die Kostenposition dieses Belegs ist eine Korrektur und wurde verworfen\. Zuerst muss eine neue Korrektur erstellt werden/
          : /Die letzte Korrektur der Kostenposition dieses Belegs wurde verworfen\. Zuerst muss eine neue Korrektur erstellt werden/ };
  if (end === 1) return { form: true, target: null, text: null, link: null };
  return { form: true, target: id, link: [end === 2 ? "Zur Korrektur der Kostenposition" : "Zur letzten Korrektur der Kostenposition", `/kosten/${id}`],
    text: new RegExp(`wird an ${end === 2 ? "die Korrektur" : "die letzte Korrektur"} der Kostenposition angehängt; die bestehende Version bleibt an der ${stays} Kostenposition erhalten`) };
}
const cardWithOther = (guard: (typeof guardCases)[number]) => guard.taken && guard.shape[guard.shape.length - 1] !== "confirmed" && guard.shape[guard.shape.length - 1] !== "rejected"
  ? { form: false, target: null, link: ["Zum anderen Beleg", "/belege/doc-9"],
      text: new RegExp(`An ${guard.shape.length === 2 ? "der Korrektur" : "der letzten Korrektur"} der Kostenposition hängt bereits ein anderer Beleg; die neue Version dieses Belegs kann dort nicht angehängt werden`) }
  : cardFor(guard);

it("enumerates every chain of length 1 to 3 that the backend can produce, each with and without another receipt on its end", () => {
  expect(possibleChains).toHaveLength(21);
  expect(guardCases).toHaveLength(40);
});

it.each(guardCases.map((guard) => [nameOf(guard), guard] as const))("offers a form only where the API accepts the upload, and says what is true of the receipt's cost item: %s", async (_name, guard) => {
  const { shape, counted, taken } = guard;
  const expected = cardWithOther(guard);
  const items = shape.map((kind, index) => costItem(kind === "open" ? "needs_review" : kind, { id: `cost-${index + 1}`, counted_entry_id: counted,
    superseded_by_id: index + 1 < shape.length ? `cost-${index + 2}` : null }));
  const [first, ...later] = items;
  const endId = `cost-${shape.length}`;
  const answer = (form: FormData) => {
    const code = apiAnswer(shape, taken, (form.get("cost_entry_id") as string | null) ?? null);
    return code === "accepted" ? json(receiptOf(endId, { id: "doc-2", version: 2 }), 201)
      : json({ detail: { code, message: `Refused: ${code}` } }, 409);
  };
  const { uploads, requested } = openReceipt(receiptOf("cost-1"), first, answer, later, taken ? { [endId]: [otherReceipt(endId)] } : {});
  const card = await versionCard();
  await waitFor(() => expect(within(card).queryByText("Lade…")).not.toBeInTheDocument());

  // The table of the API: a form is offered exactly where some target is accepted, and no other card offers one.
  const accepted = [null, ...items.map((item) => item.id)].filter((target) => apiAnswer(shape, taken, target) === "accepted");
  expect(expected.form).toBe(accepted.length > 0);
  if (expected.form) expect(accepted).toContain(expected.target);

  if (expected.text) expect(within(card).getByText(expected.text)).toBeVisible();
  else expect(within(card).queryByText(/Korrektur|bestätigt|verworfen|hängt|angehängt/)).not.toBeInTheDocument();
  if (expected.link) expect(within(card).getByRole("link", { name: expected.link[0] })).toHaveAttribute("href", expected.link[1]);
  expect(within(card).queryAllByRole("link")).toHaveLength(expected.link ? 1 : 0);
  // What is said of the receipt's own cost item is true of it: "confirmed and frozen" only for a confirmed one.
  if (shape[0] !== "confirmed") expect(within(card).queryByText(/Die Kostenposition dieses Belegs ist bestätigt|an der bestätigten Kostenposition/)).not.toBeInTheDocument();
  if (shape[0] !== "rejected") expect(within(card).queryByText(/Die Kostenposition dieses Belegs (wurde verworfen|ist eine Korrektur)|an der verworfenen Kostenposition/)).not.toBeInTheDocument();
  expect(within(card).queryByText("Lade…")).not.toBeInTheDocument();
  expect(within(card).queryByRole("alert")).not.toBeInTheDocument();

  if (expected.form) {
    expect(within(card).getByRole("button", { name: "Version erstellen" })).toBeVisible();
    chooseVersion();
    fireEvent.click(within(card).getByRole("button", { name: "Version erstellen" }));
    await screen.findByText("Zweite Version geöffnet");
    expect(uploads).toHaveLength(1);
    if (expected.target) expect(uploads[0].get("cost_entry_id")).toBe(expected.target);
    else expect(uploads[0].has("cost_entry_id")).toBe(false);
  } else {
    expect(within(card).queryByRole("button", { name: "Version erstellen" })).not.toBeInTheDocument();
    expect(within(card).queryByLabelText("Datei der neuen Version")).not.toBeInTheDocument();
    expect(uploads).toHaveLength(0);
  }
  // Requests stay bounded: the chain item by item (never the confirmed item before a rejected first one), the receipts only on an open end that is a correction.
  expect(requested.filter((url) => url.startsWith("/api/cost-entries/"))).toEqual(items.map((item) => `/api/cost-entries/${item.id}`));
  expect(requested.filter((url) => url.startsWith("/api/invoice-documents?"))).toEqual(shape.length > 1 && shape[shape.length - 1] === "open" ? [`/api/invoice-documents?cost_entry_id=${endId}`] : []);
});

const openStoredReceipt = () => render(<MemoryRouter initialEntries={["/belege/doc-1"]}><Routes><Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} /></Routes></MemoryRouter>);
const storedReceipt = { id: "doc-1", chain_root_id: "doc-1", status: "active", released_at: null, cost_entry_id: null, version: 1, content_byte_size: 100,
  content_sha256: "a".repeat(64), extraction_payload: { suggested_category_code: null } };

it("says in German that the server could not be reached on the receipt and by its actions", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  const view = openStoredReceipt();
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
  view.unmount();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/verify")) throw new TypeError("Failed to fetch");
    if (url === "/api/cost-categories" || url === "/api/properties") return json([]);
    if (url.endsWith("/model-usage")) return json({ stages: [], total: null });
    return json(storedReceipt);
  }));
  openStoredReceipt();
  fireEvent.click(await screen.findByRole("button", { name: "Integrität prüfen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
});

function stubStoredReceipt(extraction_payload: object = storedReceipt.extraction_payload) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/cost-categories" || url === "/api/properties") return json([]);
    if (url.endsWith("/model-usage")) return json({ stages: [], total: null });
    return json({ ...storedReceipt, extraction_payload });
  }));
}

it("shows the full hash on a focusable chip and no internal chain id", async () => {
  stubStoredReceipt();
  openStoredReceipt();
  const chip = await screen.findByRole("group", { name: "a".repeat(64) });
  expect(chip).toHaveAttribute("title", "a".repeat(64));
  expect(chip).toHaveTextContent("aaaaaaaaaaaa…");
  chip.focus();
  expect(chip).toHaveFocus();
  expect(screen.queryByText("Ketten-Root")).toBeNull();
});

it.each([
  ["nothing was recognised", { suggested_category_code: null }, "Es liegen keine erkannten Angaben vor. Bitte erfassen Sie die Daten, bevor Sie den Entwurf speichern."],
  ["a proposal exists", { suggested_category_code: null, vendor_name: "Muster GmbH" }, "Die erkannten Felder wurden vorbelegt. Bitte prüfen und ergänzen Sie die Daten, bevor Sie den Entwurf speichern."],
])("words the hint of the cost form by whether %s", async (_, payload, text) => {
  stubStoredReceipt(payload);
  openStoredReceipt();
  fireEvent.click(await screen.findByText("Kostenposition erstellen"));
  expect(screen.getByText(/bevor Sie den Entwurf speichern/)).toHaveTextContent(text);
});

it("asks for property and category without dashes", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/cost-categories" || url === "/api/properties") return json([]);
    if (url.endsWith("/model-usage")) return json({ stages: [], total: null });
    return json(storedReceipt);
  }));
  openStoredReceipt();
  fireEvent.click(await screen.findByText("Kostenposition erstellen"));
  for (const [name, placeholder] of [["Objekt *", "Objekt wählen"], ["Kategorie *", "Kategorie wählen"]])
    expect(nativeSelect(screen.getByLabelText(name)).options[0].text).toBe(placeholder);
});
