import { dateValue, nativeDate } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import postcss from "postcss";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { UnitDetailPage } from "./UnitDetailPage";
import * as endpoints from "../api/endpoints";
import { AuthCtx } from "../auth/useAuth";
import type { LeaseRecord, OwnershipRecord } from "../api/types";
import { api, ApiError } from "../api/client";
import tableCss from "../components/ui/table.css?raw";
import { withRefusalView } from "../test/refusalView";

withRefusalView();

vi.mock("../components/AttachmentsPanel", () => ({
  AttachmentsPanel: ({ propertyId, unitId, personId, canWrite }: { propertyId?: string; unitId?: string; personId?: string; canWrite: boolean }) =>
    <section aria-label="Dokumente" data-property={propertyId} data-unit={unitId} data-person={personId} data-can-write={String(canWrite)} />,
}));

vi.mock("../components/MeterPanel", () => ({
  MeterPanel: ({ propertyId, unitId, canWrite }: { propertyId: string; unitId?: string; canWrite: boolean }) =>
    <section aria-label="Zähler" data-property={propertyId} data-unit={unitId} data-can-write={String(canWrite)} />,
}));

vi.mock("../api/endpoints", async (importOriginal) => ({
  ...await importOriginal<typeof endpoints>(),
  getUnitHousehold: vi.fn(), replaceUnitHousehold: vi.fn(),
  getUnit: vi.fn(), getProperty: vi.fn(), listOwnership: vi.fn(), listLeases: vi.fn(),
  listOwnerProfiles: vi.fn(), listTenantProfiles: vi.fn(), listPersons: vi.fn(),
  createOwnership: vi.fn(), createLease: vi.fn(), patchLease: vi.fn(),
}));

const original: LeaseRecord = { id: "lease", unit_id: "unit", tenant_profile_id: "tenant", valid_from: "2025-01-01", valid_to: null, base_rent: "700.00", advance_payment: "150.00", heating_advance_payment: "0.00", deposit: null, notes: "Notiz" };
const march = { id: "change", lease_agreement_id: "lease", valid_from: "2026-03-15", base_rent: "725.00", advance_payment: "175.00", heating_advance_payment: "0.00", created_at: "2026-01-01T12:00:00Z" };
const staffelRows = [
  { ...march, id: "staffel-1", valid_from: "2027-01-31", base_rent: "750.00" },
  { ...march, id: "staffel-2", valid_from: "2028-01-31", base_rent: "775.00" },
  { ...march, id: "staffel-3", valid_from: "2029-01-31", base_rent: "800.00" },
];
const indexPreview = { valid_from: "2027-01-01", previous_valid_from: "2026-01-01", previous_base_rent: "600.00", base_rent: "627.27", advance_payment: "150.00", heating_advance_payment: "0.00" };
const indexInput = { old_index: "110", new_index: "115", declaration_received_on: "2026-11-15" };
let history: typeof march[];
let failure: number | "network" | null;
let fetchMock: ReturnType<typeof vi.fn>;
function Where() { const here = useLocation(); return <p data-testid="where">{here.pathname}{here.search}</p>; }
function show(role = "OWNER_ADMIN", entry = "/objekte/property/einheiten/unit") {
  return render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={[entry]}>
      <Routes><Route path="/objekte/:propertyId/einheiten/:unitId" element={<><UnitDetailPage /><Where /></>} /></Routes>
    </MemoryRouter>
  </AuthCtx.Provider>);
}
/** Holds back the rent history and waits for its own loading line: the page and the household panel show the same text. */
async function showLoadingHistory() {
  let finish!: (response: Response) => void;
  fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve; }));
  show();
  const section = await screen.findByRole("region", { name: /^Mietänderungen:/ });
  expect(within(section).getByText("Wird geladen …")).toBeVisible();
  return finish;
}
async function openChange(index = 0) {
  const buttons = await screen.findAllByRole("button", { name: /^Miete ändern ab/ });
  await waitFor(() => expect(buttons[index]).toBeEnabled());
  fireEvent.click(buttons[index]);
  return screen.findByRole("dialog", { name: "Miete ändern" });
}
function date(value: string) { fireEvent.change(screen.getByLabelText("Gültig ab", { exact: true }), { target: { value } }); }
function money(label: string, value: string) { fireEvent.change(screen.getByLabelText(label, { exact: true }), { target: { value } }); }
function save() { fireEvent.click(screen.getByRole("button", { name: "Mietänderung speichern" })); }
function posts() { return fetchMock.mock.calls.filter(([, options]) => options?.method === "POST"); }

it("keeps unit panels mounted while a saved lease refreshes", async () => {
  let finish!: (value: never) => void;
  show();
  const panel = await screen.findByRole("region", { name: "Zähler" });
  vi.mocked(endpoints.getUnit).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  fireEvent.click(screen.getByRole("button", { name: "Bearbeiten / beenden" }));
  fireEvent.change(screen.getByLabelText("Notizen"), { target: { value: "Neue Notiz" } });
  fireEvent.click(screen.getByRole("button", { name: /^Speichern$/ }));
  expect(await screen.findByRole("status")).toHaveTextContent("Mietvertrag gespeichert.");
  expect(panel).toBeInTheDocument();
  await act(async () => finish({ id: "unit", number: "1" } as never));
});

it("aligns the amounts of the lease and rent history tables and stacks both below 1024 px", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([{ ...original, deposit: "1800.00" }]);
  show();
  const history = await screen.findByRole<HTMLTableElement>("table", { name: /^Miethistorie:/ });
  const leases = screen.getByRole("columnheader", { name: "Mieter" }).closest("table")!;
  for (const table of [leases, history]) expect(table.parentElement).toHaveClass("table-wrap--wide");
  const amount = /^(Kaltmiete|Betriebskosten-Vorauszahlung|Heizkosten-Vorauszahlung|Kaution)/;
  for (const table of [leases, history]) {
    const headings = [...table.tHead!.rows[0].cells].filter(cell => amount.test(cell.textContent!));
    expect(headings.length).toBeGreaterThanOrEqual(3);
    for (const heading of headings) {
      expect(heading).toHaveClass("numeric");
      for (const row of table.tBodies[0].rows) if (row.cells.length > heading.cellIndex) expect(row.cells[heading.cellIndex]).toHaveClass("numeric");
    }
  }
  expect(within(leases).getByText("1.800,00 €").closest("td")).toHaveClass("numeric");
});

it("holds the rent history in a frame row that takes no row tint of its own", async () => {
  show();
  const history = await screen.findByRole<HTMLTableElement>("table", { name: /^Miethistorie:/ });
  let frame = "";
  postcss.parse(tableCss).walkRules(rule => { if (rule.selector.includes(":only-child .data-table)")) frame = rule.selector; });
  const leases = screen.getByRole("columnheader", { name: "Mieter" }).closest("table")!;
  expect(history.closest("tr")).toHaveProperty("cells.length", 1);
  expect([...leases.tBodies[0].rows].map(row => row.matches(frame))).toEqual([false, true]);
  expect([...history.tBodies[0].rows].some(row => row.matches(frame))).toBe(false);
});

it.each([
  "Das Mietende würde Vorauszahlungen der finalisierten Abrechnung vom 01.01.2025 bis 31.12.2025 ändern.",
  "Die Buchungshistorie der finalisierten Abrechnung vom 02.10.2025 bis 16.10.2025 ist unvollständig. Änderungen der Vorauszahlungen lassen sich daher nicht sicher prüfen.",
])("shows the finalized statement period and retains the refused lease end for %s", async (message) => {
  vi.mocked(endpoints.patchLease).mockRejectedValueOnce(new ApiError(409, message, "lease_end_conflicts_finalized_statement"));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten / beenden" }));
  const end = screen.getByLabelText("Vertragsende", { exact: true });
  fireEvent.change(end, { target: { value: "2025-09-30" } });
  fireEvent.click(screen.getByRole("button", { name: /^Speichern$/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(dateValue(end)).toBe("2025-09-30");
  expect(endpoints.patchLease).toHaveBeenCalledWith("lease", expect.objectContaining({ valid_to: "2025-09-30" }));
});

it('submits separate advances in one effective-dated rent change', async () => {
  show();
  const dialog = await openChange();
  date('2026-04-01');
  money('Betriebskosten-Vorauszahlung (EUR)', '150,00');
  money('Heizkosten-Vorauszahlung (EUR)', '90,00');
  save();
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  expect(JSON.parse(posts()[0][1].body as string)).toMatchObject({
    advance_payment: '150.00', heating_advance_payment: '90.00', valid_from: '2026-04-01',
  });
});
it("submits a combined advance as one amount in the dated rate", async () => {
  show();
  const dialog = await openChange();
  date("2026-04-01");
  chooseOption(within(dialog).getByLabelText("Vorauszahlungsart"), "COMBINED");
  expect(within(dialog).queryByLabelText("Heizkosten-Vorauszahlung (EUR)", { exact: true })).toBeNull();
  money("Betriebskosten-Vorauszahlung inkl. Heizkosten (EUR)", "240,00");
  save();
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  expect(JSON.parse(posts()[0][1].body as string)).toMatchObject({
    advance_mode: "COMBINED", advance_payment: "240.00", heating_advance_payment: "0.00",
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
beforeEach(() => {
  vi.resetAllMocks(); vi.mocked(endpoints.getUnitHousehold).mockResolvedValue([]); history = []; failure = null;
  fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === "POST") {
      if (failure === "network") throw new TypeError("Netzwerk nicht erreichbar");
      if (failure) return new Response(JSON.stringify({ detail: "Serverprüfung fehlgeschlagen" }), { status: failure });
      if (url.endsWith("/rent-changes/index/preview")) {
        return new Response(JSON.stringify(indexPreview), { status: 200 });
      }
      if (url.endsWith("/rent-changes/index")) {
        const row = { ...march, id: "index-change", valid_from: indexPreview.valid_from, base_rent: indexPreview.base_rent, advance_payment: indexPreview.advance_payment };
        history.push(row);
        return new Response(JSON.stringify(row), { status: 201 });
      }
      if (url.endsWith("/rent-changes/staffel")) {
        history.push(...staffelRows);
        return new Response(JSON.stringify(staffelRows), { status: 201 });
      }
      const row = { ...march, ...JSON.parse(options.body as string), id: "new-change", lease_agreement_id: url.split("/")[3] };
      history.push(row); return new Response(JSON.stringify(row), { status: 201 });
    }
    return new Response(JSON.stringify(history), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  vi.mocked(endpoints.getUnit).mockResolvedValue({ id: "unit", number: "1" } as never);
  vi.mocked(endpoints.getProperty).mockResolvedValue({ id: "property", name: "Testhaus" } as never);
  vi.mocked(endpoints.listOwnership).mockResolvedValue([]);
  vi.mocked(endpoints.listLeases).mockResolvedValue([{
    id: "lease", unit_id: "unit", tenant_profile_id: "tenant", valid_from: "2025-01-01",
    valid_to: null, base_rent: "500.00", advance_payment: "100.00", heating_advance_payment: "0.00", deposit: null, notes: "Notiz",
  }]);
  vi.mocked(endpoints.listOwnerProfiles).mockResolvedValue([]);
  vi.mocked(endpoints.listTenantProfiles).mockResolvedValue([]);
  vi.mocked(endpoints.listPersons).mockResolvedValue([]);
  vi.mocked(endpoints.patchLease).mockResolvedValue({} as never);
});

it.each([['OWNER_ADMIN', true], ['CLERK', true], ['READ_ONLY', false], ['UNKNOWN', false]] as const)("binds the meter panel to the loaded unit and role %s", async (role, canWrite) => {
  show(role);
  const panel = await screen.findByRole("region", { name: "Zähler" });
  expect(panel).toHaveAttribute("data-property", "property");
  expect(panel).toHaveAttribute("data-unit", "unit");
  expect(panel).toHaveAttribute("data-can-write", String(canWrite));
});

it.each(['OWNER_ADMIN', 'CLERK'])("guides %s from empty tenant and owner lists to persons", async role => {
  vi.mocked(endpoints.listPersons).mockResolvedValue([
    { id: 'anna', first_name: 'Anna', last_name: 'Beispiel' },
    { id: 'bernd', first_name: 'Bernd', last_name: 'Test' },
  ] as never);
  show(role);
  fireEvent.click(await screen.findByRole('button', { name: '+ Mietvertrag' }));
  const tenantHint = screen.getByText(/Keine Person als Mieter gekennzeichnet/);
  expect(tenantHint).toHaveTextContent('Rollen / Profile → „Als Mieter kennzeichnen“');
  expect(within(tenantHint).getByRole('link', { name: 'Personen' })).toHaveAttribute('href', '/personen');
  expect(within(nativeSelect(screen.getByRole('combobox', { name: 'Mieter *' }))).getAllByRole('option', { hidden: true })).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '+ Eigentum' }));
  const ownerHint = screen.getByText(/Keine Person als Eigentümer gekennzeichnet/);
  expect(ownerHint).toHaveTextContent('Rollen / Profile → „Als Eigentümer kennzeichnen“');
  expect(within(ownerHint).getByRole('link', { name: 'Personen' })).toHaveAttribute('href', '/personen');
});

it('omits each hint when its profile list is populated', async () => {
  vi.mocked(endpoints.listPersons).mockResolvedValue([{ id: 'anna', first_name: 'Anna', last_name: 'Beispiel' }] as never);
  vi.mocked(endpoints.listTenantProfiles).mockResolvedValue([{ id: 'tenant-anna', person_id: 'anna' }] as never);
  vi.mocked(endpoints.listOwnerProfiles).mockResolvedValue([{ id: 'owner-anna', person_id: 'anna' }] as never);
  show();
  fireEvent.click(await screen.findByRole('button', { name: '+ Mietvertrag' }));
  fireEvent.click(screen.getByRole('button', { name: '+ Eigentum' }));
  expect(screen.queryByText(/Keine Person als/)).not.toBeInTheDocument();
  expect(within(nativeSelect(screen.getByRole('combobox', { name: 'Mieter *' }))).getByRole('option', { hidden: true, name: 'Anna Beispiel' })).toBeInTheDocument();
  expect(within(nativeSelect(screen.getByRole('combobox', { name: 'Eigentümer *' }))).getByRole('option', { hidden: true, name: 'Anna Beispiel' })).toBeInTheDocument();
});

it.each(['READ_ONLY', 'UNKNOWN'])("keeps profile guidance inside write forms for %s", async role => {
  show(role);
  await screen.findByRole('region', { name: 'Zähler' });
  expect(screen.queryByRole('button', { name: '+ Mietvertrag' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '+ Eigentum' })).not.toBeInTheDocument();
  expect(screen.queryByText(/Keine Person als/)).not.toBeInTheDocument();
});

it("creates a lease contract only after confirming its legal caveat", async () => {
  fetchMock.mockImplementation(async (url: string, options?: RequestInit) => {
    if (url.endsWith('/contract') && options?.method === 'POST') return new Response(JSON.stringify({
      id: 'document', subject: 'Mietvertrag', pdf_url: '/api/letters/documents/document/pdf',
    }), { status: 201 });
    return new Response('[]', { status: 200 });
  });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Mietvertrag erstellen' }));
  const dialog = await screen.findByRole('dialog', { name: 'Mietvertrag erstellen' });
  expect(within(dialog).getByText(/Vorlage; rechtliche Prüfung erforderlich/)).toBeVisible();
  expect(within(dialog).getByText(/Die Mietbeträge gelten zum gewählten Dokumentdatum/)).toBeVisible();
  expect(within(dialog).getByText(/nach Mietende, zeigt das PDF die Beträge vom letzten Miettag/)).toBeVisible();
  expect(posts()).toHaveLength(0);
  fireEvent.change(within(dialog).getByLabelText('Übergabedatum'), { target: { value: '2026-01-02' } });
  fireEvent.change(within(dialog).getByLabelText('Freitext: weitere Vereinbarungen'), { target: { value: 'Gartenmitbenutzung prüfen' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'PDF erstellen und speichern' }));
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect(posts()[0][0]).toBe('/api/leases/lease/contract');
  expect(JSON.parse(posts()[0][1].body)).toMatchObject({ handover_date: '2026-01-02', agreements: 'Gartenmitbenutzung prüfen' });
  expect(await screen.findByRole('link', { name: /Mietvertrag.*PDF öffnen/ })).toHaveAttribute('href', '/api/letters/documents/document/pdf');
});

it.each(['READ_ONLY', 'UNKNOWN'])("hides document creation for %s", async role => {
  show(role);
  await screen.findByRole('region', { name: 'Zähler' });
  expect(screen.queryByRole('button', { name: 'Mietvertrag erstellen' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Übergabeprotokoll' })).not.toBeInTheDocument();
});

it('preserves contract inputs and reports a network failure in German', async () => {
  fetchMock.mockImplementation(async (_url: string, options?: RequestInit) => {
    if (options?.method === 'POST') throw new TypeError('Failed to fetch');
    return new Response('[]', { status: 200 });
  });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Mietvertrag erstellen' }));
  const dialog = await screen.findByRole('dialog', { name: 'Mietvertrag erstellen' });
  fireEvent.change(within(dialog).getByLabelText('Übergabedatum'), { target: { value: '2026-01-02' } });
  fireEvent.change(within(dialog).getByLabelText('Freitext: weitere Vereinbarungen'), { target: { value: 'Bitte beibehalten' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'PDF erstellen und speichern' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Verbindung fehlgeschlagen. Bitte erneut versuchen.');
  expect(within(dialog).getByLabelText('Freitext: weitere Vereinbarungen')).toHaveValue('Bitte beibehalten');
});

it.each([
  [401, 'Bitte melden Sie sich erneut an.'],
  [403, 'Keine Berechtigung für Vertragsdokumente.'],
  [404, 'Vertragsdaten oder Zähler nicht zugänglich.'],
  [503, 'Vertragsdokument konnte nicht gespeichert oder geladen werden. Bitte versuchen Sie es erneut.'],
])('localizes document failure %s and keeps the draft', async (status, message) => {
  fetchMock.mockImplementation(async (_url: string, options?: RequestInit) => new Response(
    options?.method === 'POST' ? JSON.stringify({ detail: 'Objektdaten nicht gefunden oder nicht zugänglich.' }) : '[]',
    { status: options?.method === 'POST' ? Number(status) : 200 },
  ));
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Mietvertrag erstellen' }));
  const dialog = await screen.findByRole('dialog', { name: 'Mietvertrag erstellen' });
  fireEvent.change(within(dialog).getByLabelText('Übergabedatum'), { target: { value: '2026-01-02' } });
  fireEvent.change(within(dialog).getByLabelText('Freitext: weitere Vereinbarungen'), { target: { value: 'Bitte beibehalten' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'PDF erstellen und speichern' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(String(message));
  expect(within(dialog).getByLabelText('Freitext: weitere Vereinbarungen')).toHaveValue('Bitte beibehalten');
});

it("prefills handover meters, preserves failed inputs and saves a move-out for an ended lease", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([{ ...original, valid_to: '2026-01-31' }]);
  let refused = true;
  fetchMock.mockImplementation(async (url: string, options?: RequestInit) => {
    if (url.startsWith('/api/meters?')) return new Response(JSON.stringify([{ id: 'meter', meter_number: 'W37', meter_type: 'KALTWASSER' }]), { status: 200 });
    if (url === '/api/meters/meter/readings') return new Response(JSON.stringify([{ id: 'reading', reading_date: '2026-01-01', value: '100.0000' }]), { status: 200 });
    if (url.endsWith('/handover') && options?.method === 'POST') return refused
      ? new Response(JSON.stringify({ detail: 'Zählerstand darf nicht kleiner sein.' }), { status: 422 })
      : new Response(JSON.stringify({ id: 'protocol', subject: 'Übergabeprotokoll · Auszug', pdf_url: '/api/letters/documents/protocol/pdf' }), { status: 201 });
    return new Response('[]', { status: 200 });
  });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Übergabeprotokoll' }));
  const dialog = await screen.findByRole('dialog', { name: 'Übergabeprotokoll' });
  expect(await within(dialog).findByLabelText('Zählerstand W37')).toHaveValue('100,0000');
  chooseOption(within(dialog).getByLabelText('Art'), 'Auszug');
  fireEvent.change(within(dialog).getByLabelText('Übergabedatum'), { target: { value: '2026-02-01' } });
  fireEvent.change(within(dialog).getByLabelText('Anwesende Parteien'), { target: { value: 'Frida und Ada' } });
  fireEvent.change(within(dialog).getByLabelText('Unterschriften (Namen)'), { target: { value: 'Frida; Ada' } });
  fireEvent.change(within(dialog).getByLabelText('Zählerstand W37'), { target: { value: '99,5' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Protokoll und Ablesungen speichern' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Zählerstand');
  expect(within(dialog).getByLabelText('Zählerstand W37')).toHaveValue('99,5');
  expect(screen.queryByRole('link', { name: /Auszug.*PDF öffnen/ })).not.toBeInTheDocument();
  refused = false;
  fireEvent.change(within(dialog).getByLabelText('Zählerstand W37'), { target: { value: '1.234,5678' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Protokoll und Ablesungen speichern' }));
  expect(await screen.findByRole('link', { name: /Auszug.*PDF öffnen/ })).toBeVisible();
  const payload = JSON.parse(posts().at(-1)![1].body);
  expect(payload).toMatchObject({ date: '2026-02-01', type: 'Auszug', parties: 'Frida und Ada', readings: [{ meter_id: 'meter', value: '1234.5678' }] });
  expect(fetchMock.mock.calls.filter(([url, options]) => url.endsWith('/readings') && options?.method === 'POST')).toHaveLength(0);
});

it.each([null, '0100,00'])("omits an unchanged prefilled handover reading (%s)", async value => {
  fetchMock.mockImplementation(async (url: string, options?: RequestInit) => {
    if (url.startsWith('/api/meters?')) return new Response(JSON.stringify([{ id: 'meter', meter_number: 'W37', meter_type: 'KALTWASSER' }]), { status: 200 });
    if (url === '/api/meters/meter/readings') return new Response(JSON.stringify([{ id: 'reading', reading_date: '2026-01-01', value: '100.0000' }]), { status: 200 });
    if (url.endsWith('/handover') && options?.method === 'POST') return new Response(JSON.stringify({
      id: 'protocol', subject: 'Übergabeprotokoll', pdf_url: '/api/letters/documents/protocol/pdf',
    }), { status: 201 });
    return new Response('[]', { status: 200 });
  });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Übergabeprotokoll' }));
  const dialog = await screen.findByRole('dialog', { name: 'Übergabeprotokoll' });
  const reading = await within(dialog).findByLabelText('Zählerstand W37');
  expect(reading).toHaveValue('100,0000');
  if (value !== null) fireEvent.change(reading, { target: { value } });
  fireEvent.change(within(dialog).getByLabelText('Übergabedatum'), { target: { value: '2026-02-01' } });
  fireEvent.change(within(dialog).getByLabelText('Unterschriften (Namen)'), { target: { value: 'Frida; Ada' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Protokoll und Ablesungen speichern' }));
  await screen.findByRole('link', { name: /PDF öffnen/ });
  expect(JSON.parse(posts().at(-1)![1].body).readings).toEqual([]);
});

it("prefills a backdated handover from its preceding reading day", async () => {
  fetchMock.mockImplementation(async (url: string, options?: RequestInit) => {
    if (url.startsWith('/api/meters?')) return new Response(JSON.stringify([{ id: 'meter', meter_number: 'W37', meter_type: 'KALTWASSER' }]), { status: 200 });
    if (url === '/api/meters/meter/readings') return new Response(JSON.stringify([
      { id: 'january', reading_date: '2026-01-01', value: '100.0000' },
      { id: 'march', reading_date: '2026-03-01', value: '300.0000' },
    ]), { status: 200 });
    if (url.endsWith('/handover') && options?.method === 'POST') return new Response(JSON.stringify({
      id: 'protocol', subject: 'Übergabeprotokoll', pdf_url: '/api/letters/documents/protocol/pdf',
    }), { status: 201 });
    return new Response('[]', { status: 200 });
  });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Übergabeprotokoll' }));
  const dialog = await screen.findByRole('dialog', { name: 'Übergabeprotokoll' });
  const reading = await within(dialog).findByLabelText('Zählerstand W37');
  expect(reading).toHaveValue('300,0000');
  fireEvent.change(within(dialog).getByLabelText('Übergabedatum'), { target: { value: '2026-02-01' } });
  expect(reading).toHaveValue('100,0000');
  fireEvent.change(reading, { target: { value: '250,5' } });
  fireEvent.change(within(dialog).getByLabelText('Übergabedatum'), { target: { value: '2026-02-02' } });
  expect(reading).toHaveValue('250,5');
  fireEvent.change(reading, { target: { value: '100,0000' } });
  fireEvent.change(within(dialog).getByLabelText('Unterschriften (Namen)'), { target: { value: 'Frida; Ada' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Protokoll und Ablesungen speichern' }));
  await screen.findByRole('link', { name: /PDF öffnen/ });
  expect(JSON.parse(posts().at(-1)![1].body).readings).toEqual([]);
});

it("ends an existing lease without resending unchanged monetary fields", async () => {
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: "Bearbeiten / beenden" }));
  expect(screen.getByRole("combobox", { name: /^Mieter \*$/ })).toHaveAccessibleName("Mieter *");
  expect(screen.getByLabelText("Vertragsbeginn *")).toBeDisabled();
  await user.type(screen.getByLabelText("Vertragsende"), "2025-12-31");
  await user.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(endpoints.patchLease).toHaveBeenCalledWith("lease", {
    valid_to: "2025-12-31", notes: "Notiz",
  }));
  expect(endpoints.createLease).not.toHaveBeenCalled();
});

it("loads dated history with a clear original-contract source", async () => {
  history = [march]; show();
  expect(await screen.findByText("15.03.2026")).toBeVisible();
  expect(screen.getByText("Originalvertrag")).toBeVisible();
  expect(screen.getByText("Mietänderung")).toBeVisible();
  expect(screen.getByText("725,00 €")).toBeVisible();
  expect(fetchMock).toHaveBeenCalledWith("/api/leases/lease/rent-changes", expect.anything());
});

it("posts April 750/150 exactly, keeps original lease money and persists on reload", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([original]);
  const view = show(); await openChange(); date("2026-04-01");
  expect(screen.getByLabelText("Betriebskosten-Vorauszahlung (EUR)", { exact: true })).toHaveValue("150,00");
  money("Kaltmiete (EUR)", "750,00"); save();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(posts()).toHaveLength(1);
  expect(posts()[0][0]).toBe("/api/leases/lease/rent-changes");
  expect(JSON.parse(posts()[0][1].body)).toEqual({ valid_from: "2026-04-01", base_rent: "750.00", advance_payment: "150.00", heating_advance_payment: "0.00" });
  expect(original.base_rent).toBe("700.00"); expect(original.advance_payment).toBe("150.00");
  expect(endpoints.patchLease).not.toHaveBeenCalled(); expect(endpoints.createLease).not.toHaveBeenCalled();
  expect(await screen.findByText("01.04.2026")).toBeVisible();
  view.unmount(); show(); expect(await screen.findByText("01.04.2026")).toBeVisible();
});

it("prefills the full rate at the chosen date, preserving NK on a subsequent change", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([original]);
  history = [march, { ...march, id: "later", valid_from: "2026-06-01", base_rent: "800.00", advance_payment: "200.00", heating_advance_payment: "0.00" }];
  show(); await openChange(); date("2026-02-01");
  expect(screen.getByLabelText("Kaltmiete (EUR)", { exact: true })).toHaveValue("700,00");
  date("2026-04-01");
  expect(screen.getByLabelText("Kaltmiete (EUR)", { exact: true })).toHaveValue("725,00");
  expect(screen.getByLabelText("Betriebskosten-Vorauszahlung (EUR)", { exact: true })).toHaveValue("175,00");
  money("Kaltmiete (EUR)", "750"); save();
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect(JSON.parse(posts()[0][1].body).advance_payment).toBe("175.00");
});

it.each([409, 422, 403, 404, "network"] as const)("preserves inputs and retries after POST failure %s", async status => {
  failure = status; show(); await openChange(); date("2026-04-01");
  money("Kaltmiete (EUR)", "750,25"); money("Betriebskosten-Vorauszahlung (EUR)", "175,10"); save();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeVisible();
  expect(screen.getByLabelText("Kaltmiete (EUR)", { exact: true })).toHaveValue("750,25");
  expect(screen.getByLabelText("Betriebskosten-Vorauszahlung (EUR)", { exact: true })).toHaveValue("175,10");
  failure = null; save();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument()); expect(posts()).toHaveLength(2);
});

it("loads history read-only without exposing the change action", async () => {
  history = [march]; show("READ_ONLY"); expect(await screen.findByText("15.03.2026")).toBeVisible();
  expect(screen.queryByRole("button", { name: /^Miete ändern ab/ })).not.toBeInTheDocument();
});

it.each(["", "-1", "1e3", "1.001", "NaN", "1.23,56", "1000000000000"])("rejects invalid money %s without POST", async value => {
  show(); await openChange(); date("2026-04-01"); money("Kaltmiete (EUR)", value); save();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeVisible(); expect(posts()).toHaveLength(0);
});

it.each(["", "2024-12-31", "2026-05-01", "2026-02-30"])("rejects invalid or out-of-lease date %s", async value => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([{ ...original, valid_to: "2026-04-30" }]);
  show(); await openChange(); date(value); save();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeVisible(); expect(posts()).toHaveLength(0);
});

it("accepts the inclusive lease end and a zero advance", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([{ ...original, valid_to: "2026-04-30" }]);
  show(); await openChange(); date("2026-04-30"); money("Betriebskosten-Vorauszahlung (EUR)", "0"); save();
  await waitFor(() => expect(posts()).toHaveLength(1)); expect(JSON.parse(posts()[0][1].body).advance_payment).toBe("0.00");
});

it("rejects an already recorded date without POST", async () => {
  history = [march]; show(); await openChange(); date(march.valid_from); save();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent(/bereits/); expect(posts()).toHaveLength(0);
});

it("locks double submission synchronously until completion", async () => {
  show(); await openChange(); date("2026-04-01");
  let finish!: (response: Response) => void;
  fetchMock.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  const form = screen.getByRole("button", { name: "Mietänderung speichern" }).closest("form")!;
  fireEvent.submit(form); fireEvent.submit(form); expect(posts()).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Abbrechen" })).toBeDisabled();
  finish(new Response(JSON.stringify({ ...march, valid_from: "2026-04-01" }), { status: 201 }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

it("couples the selected contract and its history exactly", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([original, { ...original, id: "lease-two", base_rent: "900.00", advance_payment: "250.00", heating_advance_payment: "0.00" }]);
  show(); await openChange(1); date("2026-04-01");
  expect(screen.getByLabelText("Betriebskosten-Vorauszahlung (EUR)", { exact: true })).toHaveValue("250,00"); save();
  await waitFor(() => expect(posts()).toHaveLength(1)); expect(posts()[0][0]).toBe("/api/leases/lease-two/rent-changes");
  expect(fetchMock.mock.calls.some(([url]) => url === "/api/leases/lease/rent-changes")).toBe(true);
});

it("shows history loading/error, disables changes and retries GET", async () => {
  const finish = await showLoadingHistory();
  expect(screen.getByRole("button", { name: /^Miete ändern ab/ })).toBeDisabled();
  finish(new Response(JSON.stringify({ detail: "Verlauf nicht erreichbar" }), { status: 500 }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Verlauf nicht erreichbar");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await waitFor(() => expect(screen.getByRole("button", { name: /^Miete ändern ab/ })).toBeEnabled());
});

it("cancels without mutation", async () => {
  show(); await openChange(); fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument(); expect(posts()).toHaveLength(0);
});

it("never prefills another contract's history", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([original, { ...original, id: "lease-two", valid_from: "2026-01-01", base_rent: "900.00", advance_payment: "250.00", heating_advance_payment: "0.00" }]);
  const secondChange = { ...march, id: "second-change", lease_agreement_id: "lease-two", base_rent: "950.00", advance_payment: "275.00", heating_advance_payment: "0.00" };
  fetchMock.mockImplementation(async (url: string, options?: RequestInit) => {
    if (options?.method === "POST") return new Response(JSON.stringify({ ...secondChange, ...JSON.parse(options.body as string), id: "new-second-change" }), { status: 201 });
    return new Response(JSON.stringify(url.includes("lease-two") ? [secondChange] : [march]), { status: 200 });
  });
  show(); await openChange(1); date("2026-04-01");
  expect(screen.getByLabelText("Kaltmiete (EUR)", { exact: true })).toHaveValue("950,00");
  expect(screen.getByLabelText("Betriebskosten-Vorauszahlung (EUR)", { exact: true })).toHaveValue("275,00");
  save(); await waitFor(() => expect(posts()).toHaveLength(1));
  expect(posts()[0][0]).toBe("/api/leases/lease-two/rent-changes");
  expect(JSON.parse(posts()[0][1].body)).toEqual({ valid_from: "2026-04-01", base_rent: "950.00", advance_payment: "275.00", heating_advance_payment: "0.00" });
});

it.each(["", "-0.01", "0.001", "Infinity"])("rejects invalid advance %s without POST", async value => {
  show(); await openChange(); date("2026-04-01"); money("Betriebskosten-Vorauszahlung (EUR)", value); save();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeVisible(); expect(posts()).toHaveLength(0);
});

it("normalizes cent amounts exactly without floating-point rounding", async () => {
  show("CLERK"); await openChange(); date("2026-04-01");
  money("Kaltmiete (EUR)", "000750,29"); money("Betriebskosten-Vorauszahlung (EUR)", "0.01"); save();
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect(JSON.parse(posts()[0][1].body)).toEqual({ valid_from: "2026-04-01", base_rent: "750.29", advance_payment: "0.01", heating_advance_payment: "0.00" });
});

it("accepts the full Numeric(14,2) API bound without truncation", async () => {
  show(); await openChange(); date("2026-04-01");
  money("Kaltmiete (EUR)", "999999999999.99");
  money("Betriebskosten-Vorauszahlung (EUR)", "999999999999,99"); save();
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect(JSON.parse(posts()[0][1].body)).toEqual({
    valid_from: "2026-04-01", base_rent: "999999999999.99", advance_payment: "999999999999.99", heating_advance_payment: "0.00",
  });
});

it("keeps a pending mutation's dialog open on Escape or close button", async () => {
  show(); await openChange(); date("2026-04-01");
  let finish!: (response: Response) => void;
  fetchMock.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  save();
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  fireEvent.click(screen.getByRole("button", { name: "Schließen" }));
  expect(screen.getByRole("dialog", { name: "Miete ändern" })).toBeVisible();
  expect(screen.getByLabelText("Gültig ab", { exact: true })).toBeDisabled();
  expect(posts()).toHaveLength(1);
  finish(new Response(JSON.stringify({ ...march, valid_from: "2026-04-01" }), { status: 201 }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

const originalOwner: OwnershipRecord = {
  id: "ownership-old", unit_id: "unit", owner_profile_id: "seller", valid_from: "2026-01-01", valid_to: null, mea_share: "125.0000",
};
let ownerRows: OwnershipRecord[];
function ownershipSetup(rows: OwnershipRecord[] = [originalOwner]) {
  ownerRows = rows.map(row => ({ ...row }));
  vi.mocked(endpoints.listLeases).mockResolvedValue([]);
  vi.mocked(endpoints.listOwnership).mockImplementation(async () => ownerRows.map(row => ({ ...row })));
  vi.mocked(endpoints.listOwnerProfiles).mockResolvedValue([
    { id: "seller", person_id: "person-seller", notes: "" }, { id: "buyer", person_id: "person-buyer", notes: "" },
  ]);
  vi.mocked(endpoints.listPersons).mockResolvedValue([
    { id: "person-seller", first_name: "Anna", last_name: "Alt" }, { id: "person-buyer", first_name: "Berta", last_name: "Neu" },
  ] as never);
  vi.mocked(endpoints.createOwnership).mockImplementation(body => api.post("/api/ownership", body));
  fetchMock.mockImplementation(async (url: string, options?: RequestInit) => {
    if (failure === "network") throw new TypeError("Netzwerk nicht erreichbar");
    if (failure) return new Response(JSON.stringify({ detail: "Eigentumsprüfung fehlgeschlagen" }), { status: failure });
    if (options?.method === "PATCH") {
      const id = url.split("/").at(-1);
      const row = { ...ownerRows.find(row => row.id === id)!, ...JSON.parse(options.body as string) };
      ownerRows = ownerRows.map(previous => previous.id === id ? row : previous);
      return new Response(JSON.stringify(row), { status: 200 });
    }
    const row = { ...JSON.parse(options?.body as string), id: "ownership-new", valid_to: null };
    ownerRows.push(row); return new Response(JSON.stringify(row), { status: 201 });
  });
}
function ownershipPatches() { return fetchMock.mock.calls.filter(([, options]) => options?.method === "PATCH"); }
async function openOwnershipEnd(index = 0) {
  fireEvent.click((await screen.findAllByRole("button", { name: "Eigentum beenden" }))[index]);
  return screen.findByRole("dialog", { name: "Eigentum beenden" });
}
function ownershipDate(value: string) { fireEvent.change(screen.getByLabelText("Letzter Eigentumstag", { exact: true }), { target: { value } }); }
function endOwnership() { fireEvent.click(within(screen.getByRole("dialog", { name: "Eigentum beenden" })).getByRole("button", { name: "Eigentum beenden" })); }

it("T26 exposes the exact ownership-end PATCH endpoint and inclusive date-only body", async () => {
  ownershipSetup(); expect(endpoints.patchOwnership).toBeTypeOf("function");
  expect(await endpoints.patchOwnership(originalOwner.id, { valid_to: "2026-06-30" })).toEqual({ ...originalOwner, valid_to: "2026-06-30" });
  expect(fetchMock).toHaveBeenCalledWith("/api/ownership/ownership-old", expect.objectContaining({ method: "PATCH", credentials: "include", body: JSON.stringify({ valid_to: "2026-06-30" }) }));
});

it("T26 ends June 30, preserves source data, persists and requires an explicit buyer POST from July 1", async () => {
  ownershipSetup(); const view = show(); const dialog = await openOwnershipEnd();
  expect(within(dialog).getByText(/Anna Alt/)).toBeVisible();
  expect(screen.getByLabelText("Letzter Eigentumstag", { exact: true })).toBeRequired();
  expect(within(dialog).queryByRole("combobox")).not.toBeInTheDocument();
  ownershipDate("2026-06-30"); endOwnership();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(ownershipPatches()).toHaveLength(1); expect(JSON.parse(ownershipPatches()[0][1].body)).toEqual({ valid_to: "2026-06-30" });
  expect(posts()).toHaveLength(0); expect(screen.getByRole("status")).toHaveTextContent(/30\.06\.2026/);
  const row = screen.getByRole("row", { name: /Anna Alt/ });
  expect(row).toHaveTextContent("01.01.2026"); expect(row).toHaveTextContent("30.06.2026"); expect(within(row).getAllByRole("cell")[3]).toHaveTextContent(/^125$/);
  expect(within(row).queryByRole("button", { name: "Eigentum beenden" })).not.toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Korrigieren" })).toBeVisible(); // an ended entry can still be corrected (#668)
  expect(nativeSelect(screen.getByRole("combobox", { name: "Eigentümer *" }))).toHaveValue("");
  expect(dateValue(screen.getByLabelText("Gültig ab *", { exact: true }))).toBe("2026-07-01");
  expect(screen.getByLabelText("Gültig bis", { exact: true })).toHaveValue("");
  expect(screen.getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("125");
  fireEvent.click(screen.getByRole("button", { name: "Speichern" })); expect(posts()).toHaveLength(0);
  chooseOption(screen.getByRole("combobox", { name: "Eigentümer *" }), "buyer");
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(posts()).toHaveLength(1)); expect(posts()[0][0]).toBe("/api/ownership");
  expect(JSON.parse(posts()[0][1].body)).toEqual({ unit_id: "unit", owner_profile_id: "buyer", valid_from: "2026-07-01", mea_share: "125" });
  await screen.findByRole("row", { name: /Berta Neu/ }); view.unmount(); show();
  expect(await screen.findByRole("row", { name: /Anna Alt/ })).toHaveTextContent("30.06.2026");
  expect(screen.getByRole("row", { name: /Berta Neu/ })).toHaveTextContent("01.07.2026");
  expect(endpoints.patchLease).not.toHaveBeenCalled(); expect(endpoints.createLease).not.toHaveBeenCalled();
});

it.each(["READ_ONLY", "UNKNOWN", "", "OWNER"])("T26 keeps ownership read-only for role %s", async role => {
  ownershipSetup(); show(role); expect(await screen.findByRole("row", { name: /Anna Alt/ })).toHaveTextContent("offen");
  expect(screen.queryByRole("button", { name: "Eigentum beenden" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "+ Eigentum" })).not.toBeInTheDocument(); expect(ownershipPatches()).toHaveLength(0); expect(posts()).toHaveLength(0);
});
it.each(["", "2025-12-31", "2026-02-30", "9999-12-31"])("T26 rejects missing, invalid, early or overflowing end %s", async value => {
  ownershipSetup(); show(); await openOwnershipEnd(); ownershipDate(value); endOwnership();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeVisible(); expect(ownershipPatches()).toHaveLength(0); expect(posts()).toHaveLength(0);
});
it.each([["2026-01-01", "2026-01-02"], ["2026-02-28", "2026-03-01"], ["2026-12-31", "2027-01-01"], ["2028-02-29", "2028-03-01"]])("T26 computes the calendar day after %s as %s without today rules", async (lastDay, nextDay) => {
  ownershipSetup(); show("CLERK"); await openOwnershipEnd(); ownershipDate(lastDay); endOwnership();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(JSON.parse(ownershipPatches()[0][1].body)).toEqual({ valid_to: lastDay }); expect(dateValue(screen.getByLabelText("Gültig ab *", { exact: true }))).toBe(nextDay); expect(posts()).toHaveLength(0);
});
it.each([403, 404, 409, 422, "network"] as const)("T26 preserves inputs after PATCH failure %s and retries", async status => {
  ownershipSetup(); failure = status; show(); await openOwnershipEnd(); ownershipDate("2026-06-30"); endOwnership();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeVisible();
  expect(dateValue(screen.getByLabelText("Letzter Eigentumstag", { exact: true }))).toBe("2026-06-30"); expect(ownerRows).toEqual([originalOwner]); expect(posts()).toHaveLength(0);
  expect(screen.queryByRole("heading", { name: "Neues Eigentum anlegen" })).not.toBeInTheDocument();
  failure = null; endOwnership(); await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument()); expect(ownershipPatches()).toHaveLength(2);
  expect(dateValue(screen.getByLabelText("Gültig ab *", { exact: true }))).toBe("2026-07-01");
});
it("T26 scopes actions and MEA to the selected open row among several owners", async () => {
  ownershipSetup([originalOwner, { ...originalOwner, id: "ownership-second", owner_profile_id: "buyer", valid_from: "2026-03-01", mea_share: "75.0000" }, { ...originalOwner, id: "ownership-ended", valid_from: "2025-01-01", valid_to: "2025-12-31" }]);
  show(); await screen.findByRole("row", { name: /Berta Neu/ }); expect(screen.getAllByRole("button", { name: "Eigentum beenden" })).toHaveLength(2);
  expect(within(await openOwnershipEnd(1)).getByText(/Berta Neu/)).toBeVisible(); ownershipDate("2026-06-30"); endOwnership();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument()); expect(ownershipPatches()[0][0]).toBe("/api/ownership/ownership-second"); expect(ownerRows[0]).toEqual(originalOwner);
  expect(screen.getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("75"); expect(nativeSelect(screen.getByRole("combobox", { name: "Eigentümer *" }))).toHaveValue("");
});
it("T26 leaves source-less MEA empty", async () => {
  ownershipSetup([{ ...originalOwner, mea_share: null }]); show(); await openOwnershipEnd(); ownershipDate("2026-06-30"); endOwnership();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument()); expect(screen.getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("");
});
it("T26 synchronously blocks duplicate submits, inputs, cancel, Escape and close while pending", async () => {
  ownershipSetup(); show(); await openOwnershipEnd(); ownershipDate("2026-06-30"); let finish!: (response: Response) => void;
  fetchMock.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; })); const dialog = screen.getByRole("dialog", { name: "Eigentum beenden" });
  const form = within(dialog).getByRole("button", { name: "Eigentum beenden" }).closest("form")!;
  fireEvent.submit(form); fireEvent.submit(form); expect(ownershipPatches()).toHaveLength(1);
  expect(screen.getByLabelText("Letzter Eigentumstag", { exact: true })).toBeDisabled(); expect(within(dialog).getByRole("button", { name: "Abbrechen" })).toBeDisabled();
  expect(within(dialog).getByRole("button", { name: "Eigentum beenden" })).toBeDisabled();
  fireEvent.keyDown(dialog, { key: "Escape" }); fireEvent.click(within(dialog).getByRole("button", { name: "Schließen" }));
  expect(screen.getByRole("dialog", { name: "Eigentum beenden" })).toBeVisible(); expect(posts()).toHaveLength(0);
  finish(new Response(JSON.stringify({ ...originalOwner, valid_to: "2026-06-30" }), { status: 200 }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument()); expect(screen.getByRole("row", { name: /Anna Alt/ })).toHaveTextContent("30.06.2026");
});
it("T26 cancels without PATCH and starts another row with clean date/error", async () => {
  ownershipSetup([originalOwner, { ...originalOwner, id: "ownership-second", owner_profile_id: "buyer" }]); show(); await openOwnershipEnd(); endOwnership();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeVisible(); ownershipDate("2026-06-30"); fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Abbrechen" })); expect(ownershipPatches()).toHaveLength(0);
  await openOwnershipEnd(1); expect(screen.getByLabelText("Letzter Eigentumstag", { exact: true })).toHaveValue(""); expect(within(screen.getByRole("dialog")).queryByRole("alert")).not.toBeInTheDocument();
});

it("T26 preserves the next-day proposal through cancel and explicit + Eigentum without selecting a buyer", async () => {
  ownershipSetup(); show(); await openOwnershipEnd(); ownershipDate("2026-06-30"); endOwnership();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  fireEvent.click(screen.getByRole("button", { name: "+ Eigentum" }));
  expect(dateValue(screen.getByLabelText("Gültig ab *", { exact: true }))).toBe("2026-07-01");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Eigentümer *" }))).toHaveValue("");
  expect(screen.getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("125");
  expect(posts()).toHaveLength(0);
});

it.each([["OWNER_ADMIN", true], ["CLERK", true], ["READ_ONLY", false], ["UNKNOWN", false]] as const)("T37 binds loaded unit document IDs for %s", async (role, canWrite) => {
  vi.mocked(endpoints.getUnit).mockResolvedValue({ id: "loaded-unit", property_id: "property", number: "1" } as never);
  show(role); const panel = await screen.findByRole("region", { name: "Dokumente" });
  expect(panel).toHaveAttribute("data-property", "property"); expect(panel).toHaveAttribute("data-unit", "loaded-unit"); expect(panel).toHaveAttribute("data-can-write", String(canWrite));
});

it("T37 ignores a late unit response after changing the route", async () => {
  let resolveOld!: (value: Awaited<ReturnType<typeof endpoints.getUnit>>) => void;
  vi.mocked(endpoints.getUnit).mockReturnValueOnce(new Promise((resolve) => { resolveOld = resolve; })).mockResolvedValue({ id: "new-unit", number: "2" } as never);
  render(<AuthCtx.Provider value={{ loading: false, session: null, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/objekte/property/einheiten/unit"]}>
    <Link to="/objekte/property/einheiten/new-unit">Andere Einheit</Link><Routes><Route path="/objekte/:propertyId/einheiten/:unitId" element={<UnitDetailPage />} /></Routes>
  </MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(screen.getByRole("link", { name: "Andere Einheit" }));
  const panel = await screen.findByRole("region", { name: "Dokumente" }); expect(panel).toHaveAttribute("data-unit", "new-unit");
  await act(async () => resolveOld({ id: "unit", number: "1" } as never));
  expect(screen.getByRole("region", { name: "Dokumente" })).toHaveAttribute("data-unit", "new-unit");
});

it.each(["CLERK", "OWNER_ADMIN", "READ_ONLY", "UNKNOWN"])("T42 offers task context creation only to writers (%s), with loaded IDs", async role => {
  vi.mocked(endpoints.getUnit).mockResolvedValue({ id: "loaded/u&1", property_id: "loaded/p&1", number: "42" } as never);
  vi.mocked(endpoints.getProperty).mockResolvedValue({ id: "loaded/p&1", name: "Loaded" } as never);
  show(role); await screen.findByRole("heading", { name: "Einheit 42" });
  const link = screen.queryByRole("link", { name: "Aufgabe anlegen" });
  if (role === "CLERK" || role === "OWNER_ADMIN") {
    expect(link).toHaveAttribute("href", "/aufgaben?property_id=loaded%2Fp%261&unit_id=loaded%2Fu%261&create=1");
  } else expect(link).toBeNull();
});

async function openStaffel() {
  const button = await screen.findByRole("button", { name: "Staffelmiete anlegen" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  return screen.findByRole("dialog", { name: "Staffelmiete anlegen" });
}
function fillStaffel() {
  money("Erste Erhöhung ab", "2027-01-31");
  money("Erhöhung (EUR)", "25,00");
  money("Intervall (Monate)", "12");
  money("Anzahl Erhöhungen", "3");
}
function saveStaffel() { fireEvent.click(screen.getByRole("button", { name: "Staffelmiete speichern" })); }

it.each(["OWNER_ADMIN", "CLERK"])("T43 posts fixed EUR staffel without start-rent metadata and preserves history (%s)", async role => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([original]);
  history = [march];
  const view = show(role); await openStaffel(); fillStaffel(); saveStaffel();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(posts()).toHaveLength(1);
  expect(posts()[0][0]).toBe("/api/leases/lease/rent-changes/staffel");
  expect(JSON.parse(posts()[0][1].body)).toEqual({
    staffel_start_date: "2027-01-31", staffel_increase_amount: "25.00", staffel_interval_months: 12, staffel_steps: 3,
  });
  const table = screen.getByRole("table", { name: /^Miethistorie:/ });
  expect(within(table).getByText("700,00 €")).toBeVisible();
  expect(within(table).getByText("725,00 €")).toBeVisible();
  for (const [validFrom, baseRent] of [["31.01.2027", "750,00 €"], ["31.01.2028", "775,00 €"], ["31.01.2029", "800,00 €"]]) {
    const rendered = within(table).getByText(validFrom).closest("tr")!;
    expect(within(rendered).getByText(baseRent)).toBeVisible();
    expect(within(rendered).getByText("175,00 €")).toBeVisible();
    expect(within(rendered).queryByRole("button")).toBeNull();
  }
  expect(endpoints.patchLease).not.toHaveBeenCalled(); expect(endpoints.createLease).not.toHaveBeenCalled();
  view.unmount(); show(role); expect(await screen.findByText("31.01.2029")).toBeVisible();
});

it.each([["5", "0.05"], ["2,75", "0.0275"], ["0.00000000000000000001", "0.0000000000000000000001"]])("T43 sends percentage %s as an exact decimal fraction", async (input, fraction) => {
  show(); await openStaffel(); fillStaffel();
  chooseOption(screen.getByLabelText("Erhöhungsart"), "percent");
  money("Erhöhung (%)", input); saveStaffel();
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect(JSON.parse(posts()[0][1].body)).toEqual({
    staffel_start_date: "2027-01-31", staffel_increase_percent: fraction, staffel_interval_months: 12, staffel_steps: 3,
  });
});

it.each(["READ_ONLY", "UNKNOWN"])("T43 does not offer staffel mutation to %s", async role => {
  show(role); await screen.findByText("Originalvertrag");
  expect(screen.queryByRole("button", { name: "Staffelmiete anlegen" })).toBeNull();
});

it.each([
  ["Erste Erhöhung ab", ""], ["Erste Erhöhung ab", "2024-12-31"],
  ["Erhöhung (EUR)", "0"], ["Erhöhung (EUR)", "-1"], ["Erhöhung (EUR)", "1.001"],
  ["Intervall (Monate)", "0"], ["Intervall (Monate)", "11"], ["Intervall (Monate)", "121"], ["Intervall (Monate)", "1.5"],
  ["Anzahl Erhöhungen", "0"], ["Anzahl Erhöhungen", "51"], ["Anzahl Erhöhungen", "2.5"],
])("T43 validates %s=%s without posting", async (label, value) => {
  show(); const dialog = await openStaffel(); fillStaffel(); money(label, value); saveStaffel();
  expect(await within(dialog).findByRole("alert")).toBeVisible(); expect(posts()).toHaveLength(0);
});

it("T43 respects inclusive lease end and rejects dates after it", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([{ ...original, valid_to: "2027-01-31" }]);
  show(); const dialog = await openStaffel(); fillStaffel();
  money("Erste Erhöhung ab", "2027-02-01"); saveStaffel();
  expect(await within(dialog).findByRole("alert")).toBeVisible(); expect(posts()).toHaveLength(0);
  money("Erste Erhöhung ab", "2027-01-31"); money("Anzahl Erhöhungen", "1"); saveStaffel();
  await waitFor(() => expect(posts()).toHaveLength(1));
});

it.each([409, 422, 403, 404, "network"] as const)("T43 retains inputs and permits retry after %s", async status => {
  failure = status; show(); const dialog = await openStaffel(); fillStaffel(); saveStaffel();
  expect(await within(dialog).findByRole("alert")).toBeVisible();
  expect(screen.getByLabelText("Erhöhung (EUR)")).toHaveValue("25,00");
  expect(dateValue(screen.getByLabelText("Erste Erhöhung ab"))).toBe("2027-01-31");
  failure = null; saveStaffel();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument()); expect(posts()).toHaveLength(2);
});

it("T43 prevents repeated submits and closing while staffel is saving", async () => {
  show(); const dialog = await openStaffel(); fillStaffel();
  let resolvePost!: (value: Response) => void;
  fetchMock.mockImplementationOnce(() => new Promise<Response>(resolve => { resolvePost = resolve; }));
  const form = dialog.querySelector("form")!;
  fireEvent.submit(form); fireEvent.submit(form); expect(posts()).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Staffelmiete speichern" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Abbrechen" })).toBeDisabled();
  fireEvent.keyDown(dialog, { key: "Escape" }); expect(dialog).toBeVisible();
  await act(async () => resolvePost(new Response(JSON.stringify(staffelRows), { status: 201 })));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

it("T43 disables staffel when history failed to load and enables it after retry", async () => {
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Historie nicht verfügbar" }), { status: 500 }));
  show(); await screen.findByRole("alert");
  expect(screen.getByRole("button", { name: "Staffelmiete anlegen" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Staffelmiete anlegen" })).toBeEnabled());
});

it.each(["", "0", "0,000", "-5", "1e2", "Infinity", "NaN", "1,2.3"])("T43 rejects invalid percentage %s", async value => {
  show(); const dialog = await openStaffel(); fillStaffel();
  chooseOption(screen.getByLabelText("Erhöhungsart"), "percent");
  money("Erhöhung (%)", value); saveStaffel();
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("positive Erhöhung in Prozent");
  expect(posts()).toHaveLength(0);
});

it("T43 switches back to EUR without sending the hidden percentage and accepts upper integer bounds", async () => {
  show(); await openStaffel(); fillStaffel();
  chooseOption(screen.getByLabelText("Erhöhungsart"), "percent");
  money("Erhöhung (%)", "5");
  chooseOption(screen.getByLabelText("Erhöhungsart"), "amount");
  money("Erhöhung (EUR)", "00025,29"); money("Intervall (Monate)", "120"); money("Anzahl Erhöhungen", "50");
  saveStaffel(); await waitFor(() => expect(posts()).toHaveLength(1));
  expect(JSON.parse(posts()[0][1].body)).toEqual({
    staffel_start_date: "2027-01-31", staffel_increase_amount: "25.29", staffel_interval_months: 120, staffel_steps: 50,
  });
});

it("T43 disables staffel until history has loaded and cancels without a mutation", async () => {
  const finish = await showLoadingHistory();
  expect(screen.getByRole("button", { name: "Staffelmiete anlegen" })).toBeDisabled();
  await act(async () => finish(new Response(JSON.stringify([]), { status: 200 })));
  await openStaffel(); fillStaffel(); fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(screen.queryByRole("dialog")).toBeNull(); expect(posts()).toHaveLength(0);
});

it("T43 checks current role again when an already-open dialog is submitted", async () => {
  function App({ role }: { role: string }) {
    return <AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
      <MemoryRouter initialEntries={["/objekte/property/einheiten/unit"]}><Routes>
        <Route path="/objekte/:propertyId/einheiten/:unitId" element={<UnitDetailPage />} />
      </Routes></MemoryRouter>
    </AuthCtx.Provider>;
  }
  const view = render(<App role="CLERK" />); await openStaffel(); fillStaffel();
  view.rerender(<App role="READ_ONLY" />); saveStaffel();
  expect(posts()).toHaveLength(0);
});

async function openIndex() {
  const button = await screen.findByRole("button", { name: "Indexmiete berechnen" });
  await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button);
  return screen.findByRole("dialog", { name: "Indexmiete berechnen" });
}
function fillIndex() {
  money("VPI alt", "110"); money("VPI neu", "115"); money("Zugang der Erklärung", "2026-11-15");
}
function calculateIndex() { fireEvent.click(screen.getByRole("button", { name: "Berechnen" })); }
async function previewIndex() {
  calculateIndex(); return screen.findByRole("button", { name: "Als Mietänderung übernehmen" });
}

it.each(["OWNER_ADMIN", "CLERK"])("T44 previews nonmutating and explicitly adopts exact server amounts (%s)", async role => {
  const lease = { ...original, valid_from: "2026-01-01", base_rent: "600.00" };
  vi.mocked(endpoints.listLeases).mockResolvedValue([lease]);
  const view = show(role); const dialog = await openIndex(); fillIndex();
  expect(within(dialog).getByText(/Destatis/)).toHaveTextContent(/gleiche.*Basis/);
  expect(within(dialog).getByText(/schriftliche Indexmietvereinbarung/)).toHaveTextContent(/Textform/);
  expect(within(dialog).getByText(/kein.*Nachweis/)).toBeVisible();
  const adopt = await previewIndex();
  expect(posts()).toHaveLength(1); expect(posts()[0][0]).toBe("/api/leases/lease/rent-changes/index/preview");
  expect(JSON.parse(posts()[0][1].body)).toEqual(indexInput); expect(history).toEqual([]);
  expect(within(dialog).getByText(/600.00/)).toBeVisible(); expect(within(dialog).getByText(/627.27/)).toBeVisible();
  expect(within(dialog).getByText(/01\.01\.2027/)).toBeVisible(); fireEvent.click(adopt);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(posts()).toHaveLength(2); expect(posts()[1][0]).toBe("/api/leases/lease/rent-changes/index");
  expect(JSON.parse(posts()[1][1].body)).toEqual({ ...indexInput, expected_base_rent: "627.27", expected_advance_payment: "150.00", expected_previous_valid_from: "2026-01-01" });
  const table = screen.getByRole("table", { name: /^Miethistorie:/ });
  expect(within(table).getByText("600,00 €")).toBeVisible(); expect(within(table).getByText("627,27 €")).toBeVisible();
  expect(within(table).getAllByText("150,00 €")).toHaveLength(2); expect(lease.base_rent).toBe("600.00");
  expect(endpoints.patchLease).not.toHaveBeenCalled(); expect(endpoints.createLease).not.toHaveBeenCalled();
  view.unmount(); show(role); expect(await screen.findByText("01.01.2027")).toBeVisible();
});

it.each(["VPI alt", "VPI neu", "Zugang der Erklärung"])("T44 invalidates preview when %s changes", async label => {
  show(); await openIndex(); fillIndex(); await previewIndex(); money(label, label === "Zugang der Erklärung" ? "2026-12-01" : "116");
  expect(screen.queryByRole("button", { name: "Als Mietänderung übernehmen" })).toBeNull(); expect(posts()).toHaveLength(1);
});

it.each(["", "0", "0,000000", "-110", "NaN", "Infinity", "1e2", "110.1234567", "1,2.3"])("T44 rejects invalid index %s without requests", async value => {
  show(); const dialog = await openIndex(); fillIndex(); money("VPI alt", value); calculateIndex();
  expect(await within(dialog).findByRole("alert")).toBeVisible(); expect(posts()).toHaveLength(0);
});

// The heading of a dialog never scrolls: a long introduction there leaves no room for the form on a short screen.
it.each([
  ["Indexmiete berechnen", openIndex, /kein automatischer Abruf/],
  ["Staffelmiete anlegen", openStaffel, /§ 557a BGB/],
] as const)("keeps only the contract in the heading of „%s“ and the explanation in the scrolling form", async (_, open, explanation) => {
  show(); const dialog = await open();
  expect(within(dialog).getByText(explanation).closest("form")?.closest(".dialog-body")).not.toBeNull();
  expect(dialog).toHaveAccessibleDescription("Name nicht verfügbar · 01.01.2025 bis offen");
});

it("T44 rejects equal normalized indices and missing receipt date", async () => {
  show(); const dialog = await openIndex(); fillIndex(); money("VPI alt", "00115,000000"); calculateIndex();
  expect(await within(dialog).findByRole("alert")).toBeVisible(); expect(posts()).toHaveLength(0);
  money("VPI alt", "110"); money("Zugang der Erklärung", ""); calculateIndex();
  expect(within(dialog).getByRole("alert")).toBeVisible(); expect(posts()).toHaveLength(0);
});

it("T44 allows decreases and sends six decimal indices without monetary arithmetic", async () => {
  show(); await openIndex(); fillIndex(); money("VPI alt", "00115,123456"); money("VPI neu", "110,123456"); await previewIndex();
  expect(JSON.parse(posts()[0][1].body)).toEqual({ ...indexInput, old_index: "115.123456", new_index: "110.123456" });
});

it.each(["READ_ONLY", "UNKNOWN"])("T44 hides index mutation from %s", async role => {
  show(role); await screen.findByText("Originalvertrag"); expect(screen.queryByRole("button", { name: "Indexmiete berechnen" })).toBeNull();
});

it.each([409, 422, 403, 404, "network"] as const)("T44 preserves inputs after preview error %s and allows recalculation", async status => {
  show(); const dialog = await openIndex(); fillIndex(); failure = status; calculateIndex();
  expect(await within(dialog).findByRole("alert")).toBeVisible(); expect(screen.getByLabelText("VPI alt")).toHaveValue("110");
  expect(screen.queryByRole("button", { name: "Als Mietänderung übernehmen" })).toBeNull();
  failure = null; await previewIndex(); expect(posts()).toHaveLength(2);
});

it("T44 discards stale preview on adoption conflict and requires recalculation", async () => {
  show(); const dialog = await openIndex(); fillIndex(); const adopt = await previewIndex(); failure = 409; fireEvent.click(adopt);
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(/erneut berechnen/);
  expect(screen.queryByRole("button", { name: "Als Mietänderung übernehmen" })).toBeNull(); expect(history).toEqual([]);
  failure = null; fireEvent.click(await previewIndex());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull()); expect(posts()).toHaveLength(4);
});

it("T44 locks preview and adoption against duplicate submits and closing", async () => {
  show(); const dialog = await openIndex(); fillIndex(); let finish!: (response: Response) => void;
  fetchMock.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  fireEvent.submit(dialog.querySelector("form")!); fireEvent.submit(dialog.querySelector("form")!); expect(posts()).toHaveLength(1);
  expect(screen.getByLabelText("VPI alt")).toBeDisabled(); expect(screen.getByRole("button", { name: "Abbrechen" })).toBeDisabled();
  fireEvent.keyDown(dialog, { key: "Escape" }); expect(dialog).toBeVisible();
  await act(async () => finish(new Response(JSON.stringify(indexPreview), { status: 200 })));
  const adopt = await screen.findByRole("button", { name: "Als Mietänderung übernehmen" });
  fetchMock.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  fireEvent.click(adopt); fireEvent.click(adopt); expect(posts()).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Berechnen" })).toBeDisabled(); expect(screen.getByRole("button", { name: "Abbrechen" })).toBeDisabled();
  await act(async () => finish(new Response(JSON.stringify({ ...march, id: "index-change", ...indexPreview }), { status: 201 })));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("T44 disables index action until history loads, supports cancellation and resets reopening", async () => {
  const finish = await showLoadingHistory();
  expect(screen.getByRole("button", { name: "Indexmiete berechnen" })).toBeDisabled();
  await act(async () => finish(new Response(JSON.stringify([]), { status: 200 })));
  await openIndex(); fillIndex(); await previewIndex(); fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(history).toEqual([]); await openIndex(); expect(screen.getByLabelText("VPI alt")).toHaveValue("");
  expect(screen.queryByRole("button", { name: "Als Mietänderung übernehmen" })).toBeNull();
});

it("T44 disables index action on history load errors until retry", async () => {
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Historie nicht verfügbar" }), { status: 500 }));
  show(); await screen.findByRole("alert"); expect(screen.getByRole("button", { name: "Indexmiete berechnen" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Indexmiete berechnen" })).toBeEnabled());
});

it("T57 hides lease creation and edit/end for READ_ONLY while keeping dated history readable", async () => {
  history = [march]; show("READ_ONLY");
  expect(await screen.findByText("15.03.2026")).toBeVisible();
  expect(screen.getByText("Originalvertrag")).toBeVisible();
  expect(screen.queryByRole("button", { name: /^\+ Mietvertrag$/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Bearbeiten / beenden" })).not.toBeInTheDocument();
  expect(endpoints.createLease).not.toHaveBeenCalled();
  expect(endpoints.patchLease).not.toHaveBeenCalled();
});

it.each([false, true])("normalizes German lease money on save (editing=%s)", async editing => {
  vi.mocked(endpoints.listTenantProfiles).mockResolvedValue([{ id: "tenant", person_id: "person" }] as never);
  show();
  fireEvent.click(await screen.findByRole("button", { name: editing ? "Bearbeiten / beenden" : "+ Mietvertrag" }));
  if (!editing) {
    chooseOption(screen.getByLabelText("Mieter *"), "tenant");
    fireEvent.change(screen.getByLabelText("Vertragsbeginn *"), { target: { value: "2026-01-01" } });
  }
  for (const [label, value] of [["Kaltmiete (EUR) *", "750,00"], ["Betriebskosten-Vorauszahlung (EUR) *", "150,00"], ["Heizkosten-Vorauszahlung (EUR) *", "90,00"], ["Kaution (EUR)", "2.250,00"]]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  const amounts = { base_rent: "750.00", advance_payment: "150.00", heating_advance_payment: "90.00", deposit: "2250.00" };
  await waitFor(() => editing
    ? expect(endpoints.patchLease).toHaveBeenCalledWith("lease", expect.objectContaining(amounts))
    : expect(endpoints.createLease).toHaveBeenCalledWith(expect.objectContaining(amounts)));
});

it.each(["Kaltmiete (EUR) *", "Betriebskosten-Vorauszahlung (EUR) *", "Heizkosten-Vorauszahlung (EUR) *", "Kaution (EUR)"])("keeps invalid lease input and reports a German field error for %s", async label => {
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten / beenden" }));
  const input = screen.getByLabelText(label);
  fireEvent.change(input, { target: { value: "abc" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/gültigen EUR-Betrag/);
  expect(input).toHaveValue("abc");
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(endpoints.patchLease).not.toHaveBeenCalled();
  expect(endpoints.createLease).not.toHaveBeenCalled();
});

it("pre-fills the stored tenancy amounts in German notation and saves them unchanged without sending them", async () => {
  vi.mocked(endpoints.listLeases).mockResolvedValue([{ ...original, base_rent: "1250.50", heating_advance_payment: "90.00", deposit: "2250.00" }] as never);
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten / beenden" }));
  expect(screen.getByLabelText("Kaltmiete (EUR) *")).toHaveValue("1.250,50");
  expect(screen.getByLabelText("Betriebskosten-Vorauszahlung (EUR) *")).toHaveValue("150,00");
  expect(screen.getByLabelText("Heizkosten-Vorauszahlung (EUR) *")).toHaveValue("90,00");
  expect(screen.getByLabelText("Kaution (EUR)")).toHaveValue("2.250,00");
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(endpoints.patchLease).toHaveBeenCalledTimes(1));
  expect(vi.mocked(endpoints.patchLease).mock.calls[0][1]).toEqual({ valid_to: null, notes: "Notiz" });
});

it("sends only the amount the user changed when a stored tenancy is edited in German notation", async () => {
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten / beenden" }));
  fireEvent.change(screen.getByLabelText("Kaltmiete (EUR) *"), { target: { value: "725,50" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(endpoints.patchLease).toHaveBeenCalledTimes(1));
  expect(vi.mocked(endpoints.patchLease).mock.calls[0][1]).toEqual({ valid_to: null, notes: "Notiz", base_rent: "725.50" });
});

it("asks for the heating advance of a new tenancy instead of assuming zero", async () => {
  show();
  fireEvent.click(await screen.findByRole("button", { name: "+ Mietvertrag" }));
  const heating = screen.getByLabelText("Heizkosten-Vorauszahlung (EUR) *");
  expect(heating).toHaveValue("");
  expect(heating).toHaveAttribute("placeholder", "0,00");
  expect(heating).toBeRequired();
});


it('saves independent household streams with an editable vacancy suggestion and explicit zero', async () => {
  const user = userEvent.setup();
  vi.mocked(endpoints.replaceUnitHousehold).mockImplementation(async (_id, rows) => rows);
  show();
  await user.click(await screen.findByRole('button', { name: 'Haushalt bearbeiten' }));
  await user.click(screen.getByRole('button', { name: 'Leerstand hinzufügen' }));
  expect(screen.getByLabelText('Personenzahl Leerstand')).toHaveValue(1);
  expect(endpoints.replaceUnitHousehold).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Personen im Leerstand ab'), { target: { value: '2026-01-01' } });
  await user.clear(screen.getByLabelText('Personenzahl Leerstand'));
  await user.type(screen.getByLabelText('Personenzahl Leerstand'), '2');
  await user.click(screen.getByRole('button', { name: 'Belegung hinzufügen' }));
  fireEvent.change(screen.getByLabelText('Personen im Haushalt ab'), { target: { value: '2026-03-01' } });
  await user.type(screen.getByLabelText('Personenzahl Belegung'), '0');
  await user.click(screen.getByRole('button', { name: 'Haushalt speichern' }));
  expect(endpoints.replaceUnitHousehold).toHaveBeenCalledWith('unit', [
    { valid_from: '2026-01-01', persons: 2, is_vacancy: true },
    { valid_from: '2026-03-01', persons: 0, is_vacancy: false },
  ]);
  expect(await screen.findByText('0 Personen ab 01.03.2026', { exact: true })).toBeVisible();
});

it('preserves household edits after a refused save', async () => {
  const user = userEvent.setup();
  vi.mocked(endpoints.replaceUnitHousehold).mockRejectedValue(new Error('Speichern fehlgeschlagen'));
  show();
  await user.click(await screen.findByRole('button', { name: 'Haushalt bearbeiten' }));
  await user.click(screen.getByRole('button', { name: 'Leerstand hinzufügen' }));
  fireEvent.change(screen.getByLabelText('Personen im Leerstand ab'), { target: { value: '2026-01-01' } });
  await user.click(screen.getByRole('button', { name: 'Haushalt speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Speichern fehlgeschlagen');
  expect(dateValue(screen.getByLabelText('Personen im Leerstand ab'))).toBe('2026-01-01');
  expect(screen.getByLabelText('Personenzahl Leerstand')).toHaveValue(1);
});

it('shows saved household history without edit actions for readonly members', async () => {
  vi.mocked(endpoints.getUnitHousehold).mockResolvedValue([{ valid_from: '2026-01-01', persons: 2, is_vacancy: false }]);
  show('READONLY');
  expect(await screen.findByText('2 Personen ab 01.01.2026', { exact: true })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Haushalt bearbeiten' })).not.toBeInTheDocument();
});

it('keeps a long household history and large saved counts readable', async () => {
  vi.mocked(endpoints.getUnitHousehold).mockResolvedValue(Array.from({ length: 24 }, (_, index) => ({
    valid_from: `${2000 + index}-01-01`, persons: 2147483647, is_vacancy: false,
  })));
  show('READONLY');
  const items = await screen.findAllByText(/^2\.147\.483\.647 Personen ab/);
  expect(items).toHaveLength(24);
  expect(items[0]).toHaveTextContent('01.01.2000');
  expect(items[23]).toHaveTextContent('01.01.2023');
});

// -- #668: a mistaken share or start date is corrected, the old entry stays visible --------

const mistakenOwner: OwnershipRecord = {
  ...originalOwner, id: "ownership-mistaken", mea_share: "30.000000",
  corrected_at: "2026-11-15T12:00:00+00:00", corrected_by_name: "Chris Admin",
};
const currentOwner: OwnershipRecord = { ...originalOwner, id: "ownership-current", mea_share: "50.000000" };
const correctionUrl = "/api/ownership/ownership-old/correction";
function correctionPosts() { return fetchMock.mock.calls.filter(([url]) => url === correctionUrl); }
async function openCorrection(index = 0) {
  fireEvent.click((await screen.findAllByRole("button", { name: "Korrigieren" }))[index]);
  return screen.findByRole("dialog", { name: "Eintrag korrigieren" });
}
function saveCorrection() { fireEvent.click(screen.getByRole("button", { name: "Korrigierten Eintrag speichern" })); }
function answerCorrection(respond: (body: { valid_from: string; mea_share: string | null }) => Response) {
  const previous = fetchMock.getMockImplementation()! as (url: string, options?: RequestInit) => Promise<Response>;
  fetchMock.mockImplementation(async (url: string, options?: RequestInit) =>
    url === correctionUrl ? respond(JSON.parse(options!.body as string)) : previous(url, options));
}

it("#668 shows a corrected entry as corrected with who and when and offers no action on it", async () => {
  ownershipSetup([mistakenOwner, currentOwner]); show();
  const rows = await screen.findAllByRole("row", { name: /Anna Alt/ });
  expect(within(rows[0]).getByText("Korrigiert")).toBeVisible();
  expect(rows[0]).toHaveTextContent(/15\.11\.2026.*Chris Admin/);
  expect(within(rows[0]).getAllByRole("cell")[3]).toHaveTextContent(/^30$/);
  expect(within(rows[0]).queryByRole("button")).not.toBeInTheDocument();
  expect(within(rows[1]).queryByText("Korrigiert")).not.toBeInTheDocument();
  expect(within(rows[1]).getAllByRole("button").map(button => button.textContent)).toEqual(["Eigentum beenden", "Korrigieren"]);
});

it("#668 says before saving that a finalized plan needs a plan correction afterwards", async () => {
  ownershipSetup(); show(); const dialog = await openCorrection();
  const text = dialog.textContent ?? "";
  expect(text).toContain("Finalisierte Abrechnungen und Wirtschaftspläne werden nicht neu berechnet.");
  expect(text).toContain("Besteht für den Zeitraum ein finalisierter Wirtschaftsplan");
  expect(text).toContain("„Korrektur erstellen“");
  expect(text).not.toContain("bleiben unverändert");
  expect(correctionPosts()).toHaveLength(0);
});

it("#668 corrects a share and a start date with one request and shows the history again", async () => {
  ownershipSetup([{ ...originalOwner, mea_share: "30.000000" }]);
  answerCorrection(body => {
    ownerRows = [{ ...ownerRows[0], corrected_at: "2026-11-15T12:00:00+00:00", corrected_by_name: "Chris Admin" },
      { ...originalOwner, id: "ownership-new", valid_from: body.valid_from, mea_share: body.mea_share }];
    return new Response(JSON.stringify(ownerRows[1]), { status: 201 });
  });
  show(); const dialog = await openCorrection();
  expect(within(dialog).getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("30");
  expect(dateValue(within(dialog).getByLabelText("Eigentum ab", { exact: true }))).toBe("2026-01-01");
  fireEvent.change(within(dialog).getByLabelText("MEA-Anteil", { exact: true }), { target: { value: "50" } });
  fireEvent.change(within(dialog).getByLabelText("Eigentum ab", { exact: true }), { target: { value: "2026-02-01" } });
  saveCorrection();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(correctionPosts()).toHaveLength(1);
  expect(JSON.parse(correctionPosts()[0][1].body)).toEqual({ valid_from: "2026-02-01", mea_share: "50" });
  expect(await screen.findByText("Korrigiert")).toBeVisible();
  expect(screen.getByRole("status")).toHaveTextContent(/Eintrag korrigiert/);
  const rows = screen.getAllByRole("row", { name: /Anna Alt/ });
  expect(rows).toHaveLength(2);
  expect(rows[1]).toHaveTextContent("01.02.2026");
});

it.each([
  ["12.125000", "12,125"], ["30.000000", "30"], ["0.500000", "0,5"], ["1000.000000", "1000"], ["300.000000", "300"],
  ["0.333333", "0,333333"],
])("#1037 opens the correction of the stored share %s with a decimal comma as %s", async (stored, shown) => {
  ownershipSetup([{ ...originalOwner, mea_share: stored }]);
  show(); const dialog = await openCorrection();
  expect(within(dialog).getByLabelText("MEA-Anteil", { exact: true })).toHaveValue(shown);
});

it("#1037 saves the pre-filled share as it is shown, so the API never receives a thousands dot", async () => {
  ownershipSetup([{ ...originalOwner, mea_share: "12.125000" }]);
  answerCorrection(body => new Response(JSON.stringify({ ...originalOwner, id: "ownership-new", valid_from: body.valid_from, mea_share: "12.125000" }), { status: 201 }));
  show(); const dialog = await openCorrection();
  fireEvent.change(within(dialog).getByLabelText("Eigentum ab", { exact: true }), { target: { value: "2026-02-01" } });
  saveCorrection();
  await waitFor(() => expect(correctionPosts()).toHaveLength(1));
  expect(JSON.parse(correctionPosts()[0][1].body)).toEqual({ valid_from: "2026-02-01", mea_share: "12,125" });
});

it("#668 sends a cleared share as null and a decimal comma as typed", async () => {
  ownershipSetup([{ ...originalOwner, mea_share: "30.000000" }]);
  answerCorrection(() => new Response(JSON.stringify({ ...originalOwner, id: "ownership-new" }), { status: 201 }));
  show(); await openCorrection();
  fireEvent.change(screen.getByLabelText("MEA-Anteil", { exact: true }), { target: { value: "" } }); saveCorrection();
  await waitFor(() => expect(correctionPosts()).toHaveLength(1));
  expect(JSON.parse(correctionPosts()[0][1].body).mea_share).toBeNull();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  await openCorrection(); fireEvent.change(screen.getByLabelText("MEA-Anteil", { exact: true }), { target: { value: "0,5" } }); saveCorrection();
  await waitFor(() => expect(correctionPosts()).toHaveLength(2));
  expect(JSON.parse(correctionPosts()[1][1].body).mea_share).toBe("0,5");
});

it.each([
  [409, "Die Korrektur überschneidet sich mit einem anderen Eintrag derselben Person in dieser Einheit."],
  [422, "Das Eigentum muss vor seinem Ende beginnen. Bitte wählen Sie einen früheren Beginn."],
] as const)("#668 keeps the dialog and the inputs after the refusal %s and shows its German message", async (status, message) => {
  ownershipSetup([{ ...originalOwner, mea_share: "30.000000" }]);
  answerCorrection(() => new Response(JSON.stringify({ detail: { code: "refusal", message } }), { status }));
  show(); const dialog = await openCorrection();
  fireEvent.change(within(dialog).getByLabelText("MEA-Anteil", { exact: true }), { target: { value: "50" } }); saveCorrection();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent(message);
  expect(within(screen.getByRole("dialog")).getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("50");
  expect(ownerRows[0].corrected_at).toBeUndefined();
  expect(screen.queryByText("Korrigiert")).not.toBeInTheDocument();
});

it("#668 asks for the start date before it sends anything", async () => {
  ownershipSetup(); show(); await openCorrection();
  fireEvent.change(screen.getByLabelText("Eigentum ab", { exact: true }), { target: { value: "" } }); saveCorrection();
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent("Bitte den Beginn des Eigentums eingeben.");
  expect(correctionPosts()).toHaveLength(0);
});

it("#668 limits the start of an ended entry to its last day", async () => {
  ownershipSetup([{ ...originalOwner, valid_to: "2026-06-30" }]); show(); await openCorrection();
  expect(nativeDate(screen.getByLabelText("Eigentum ab", { exact: true }))).toHaveAttribute("max", "2026-06-30");
});

it.each(["READ_ONLY", "UNKNOWN", ""])("#668 offers no correction to role %s but still shows corrected entries", async role => {
  ownershipSetup([mistakenOwner, currentOwner]); show(role);
  expect(await screen.findAllByRole("row", { name: /Anna Alt/ })).toHaveLength(2);
  expect(screen.getByText("Korrigiert")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Korrigieren" })).not.toBeInTheDocument();
});

it("#668 blocks a second submit while the correction is pending", async () => {
  ownershipSetup(); show(); const dialog = await openCorrection(); let finish!: (response: Response) => void;
  const previous = fetchMock.getMockImplementation()! as (url: string, options?: RequestInit) => Promise<Response>;
  fetchMock.mockImplementation((url: string, options?: RequestInit) => url === correctionUrl
    ? new Promise<Response>(resolve => { finish = resolve; }) : previous(url, options));
  fireEvent.change(within(dialog).getByLabelText("MEA-Anteil", { exact: true }), { target: { value: "50" } });
  const form = within(dialog).getByRole("button", { name: "Korrigierten Eintrag speichern" }).closest("form")!;
  fireEvent.submit(form); fireEvent.submit(form);
  expect(correctionPosts()).toHaveLength(1);
  expect(within(dialog).getByRole("button", { name: "Korrigierten Eintrag speichern" })).toBeDisabled();
  fireEvent.keyDown(dialog, { key: "Escape" });
  expect(screen.getByRole("dialog", { name: "Eintrag korrigieren" })).toBeVisible();
  finish(new Response(JSON.stringify({ ...originalOwner, id: "ownership-new" }), { status: 201 }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

// #610: the unit list and the person page open this form through the address of the unit.
const annaProfiles = () => {
  vi.mocked(endpoints.listPersons).mockResolvedValue([{ id: "anna", first_name: "Anna", last_name: "Beispiel" }, { id: "bernd", first_name: "Bernd", last_name: "Test" }] as never);
  vi.mocked(endpoints.listOwnerProfiles).mockResolvedValue([{ id: "owner-anna", person_id: "anna" }, { id: "owner-bernd", person_id: "bernd" }] as never);
};

it("opens the new ownership form with the owner of the address selected and leaves the date to the user", async () => {
  annaProfiles();
  show("CLERK", "/objekte/property/einheiten/unit?eigentum=neu&eigentuemer=owner-bernd");
  expect(await screen.findByRole("heading", { name: "Neues Eigentum anlegen" })).toBeVisible();
  expect(nativeSelect(screen.getByRole("combobox", { name: "Eigentümer *" }))).toHaveValue("owner-bernd");
  expect(screen.getByLabelText("Gültig ab *")).toHaveValue("");
  expect(screen.getByLabelText("MEA-Anteil")).toHaveValue("");
  await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent(/^\/objekte\/property\/einheiten\/unit$/));
});

it("saves the assignment made through the address with the existing form and shows it in the history", async () => {
  annaProfiles();
  vi.mocked(endpoints.createOwnership).mockResolvedValue({} as never);
  show("OWNER_ADMIN", "/objekte/property/einheiten/unit?eigentum=neu&eigentuemer=owner-anna");
  await screen.findByRole("heading", { name: "Neues Eigentum anlegen" });
  fireEvent.change(screen.getByLabelText("Gültig ab *"), { target: { value: "2020-01-01" } });
  vi.mocked(endpoints.listOwnership).mockResolvedValue([{ id: "o", unit_id: "unit", owner_profile_id: "owner-anna", valid_from: "2020-01-01", valid_to: null, mea_share: null }]);
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(endpoints.createOwnership).toHaveBeenCalledWith({ unit_id: "unit", owner_profile_id: "owner-anna", valid_from: "2020-01-01" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Eigentum gespeichert.");
  expect(screen.queryByRole("heading", { name: "Neues Eigentum anlegen" })).not.toBeInTheDocument();
  expect(await screen.findByRole("cell", { name: "Anna Beispiel" })).toBeVisible();
});

it("opens the form without an owner when the address names none, or one that is no owner of this organization", async () => {
  annaProfiles();
  const first = show("CLERK", "/objekte/property/einheiten/unit?eigentum=neu");
  expect(nativeSelect(await screen.findByRole("combobox", { name: "Eigentümer *" }))).toHaveValue("");
  first.unmount();
  show("CLERK", "/objekte/property/einheiten/unit?eigentum=neu&eigentuemer=unknown");
  expect(nativeSelect(await screen.findByRole("combobox", { name: "Eigentümer *" }))).toHaveValue("");
});

it("explains the missing owner profile in the form that the address opens", async () => {
  show("CLERK", "/objekte/property/einheiten/unit?eigentum=neu");
  expect(await screen.findByText(/Keine Person als Eigentümer gekennzeichnet/)).toBeVisible();
});

it("opens nothing for another request, for a reader, or after the form was closed", async () => {
  annaProfiles();
  const other = show("CLERK", "/objekte/property/einheiten/unit?eigentuemer=owner-anna");
  await screen.findByRole("region", { name: "Zähler" });
  expect(screen.queryByRole("heading", { name: "Neues Eigentum anlegen" })).not.toBeInTheDocument();
  other.unmount();
  const reader = show("READ_ONLY", "/objekte/property/einheiten/unit?eigentum=neu&eigentuemer=owner-anna");
  await screen.findByRole("region", { name: "Zähler" });
  expect(screen.queryByRole("heading", { name: "Neues Eigentum anlegen" })).not.toBeInTheDocument();
  reader.unmount();
  show("CLERK", "/objekte/property/einheiten/unit?eigentum=neu");
  fireEvent.click(await screen.findByRole("button", { name: "Abbrechen" }));
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Neues Eigentum anlegen" })).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: "+ Eigentum" })).toBeEnabled();
});

// -- #1401: the forms of the unit page ------------------------------------------------------

function chooseOwnerAndDate() {
  chooseOption(screen.getByRole("combobox", { name: "Eigentümer *" }), "buyer");
  fireEvent.change(screen.getByLabelText("Gültig ab *", { exact: true }), { target: { value: "2027-01-01" } });
}

it("keeps what was typed when the button of the open ownership form is pressed again, and returns the focus to it", async () => {
  ownershipSetup(); show();
  const add = await screen.findByRole("button", { name: "+ Eigentum" });
  fireEvent.click(add);
  fireEvent.change(screen.getByLabelText("MEA-Anteil", { exact: true }), { target: { value: "17" } });
  fireEvent.click(add);
  expect(screen.getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("17");
  expect(screen.getByRole("combobox", { name: "Eigentümer *" })).toHaveFocus();
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(add).toHaveFocus();
});

it("keeps what was typed when the button of the open lease form is pressed again, and returns the focus to it", async () => {
  show();
  const edit = await screen.findByRole("button", { name: "Bearbeiten / beenden" });
  const add = screen.getByRole("button", { name: "+ Mietvertrag" });
  for (const opener of [edit, add]) {
    fireEvent.click(opener);
    fireEvent.change(screen.getByLabelText("Notizen"), { target: { value: "Neu notiert" } });
    fireEvent.click(opener);
    expect(screen.getByLabelText("Notizen")).toHaveValue("Neu notiert");
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(opener).toHaveFocus();
  }
  fireEvent.click(edit);
  fireEvent.click(add);
  expect(screen.getByRole("heading", { name: "Neuen Mietvertrag anlegen" })).toBeVisible();
});

it("drops the confirmation of the last save when the next new form opens", async () => {
  ownershipSetup(); show();
  fireEvent.click(await screen.findByRole("button", { name: "+ Eigentum" }));
  chooseOwnerAndDate();
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Eigentum gespeichert.");
  fireEvent.click(await screen.findByRole("button", { name: "+ Eigentum" }));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("drops the confirmation of a saved lease when the next new lease form opens", async () => {
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten / beenden" }));
  fireEvent.click(screen.getByRole("button", { name: /^Speichern$/ }));
  expect(await screen.findByRole("status")).toHaveTextContent("Mietvertrag gespeichert.");
  fireEvent.click(screen.getByRole("button", { name: "+ Mietvertrag" }));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("keeps asking for the next owner while that form is open, and writes its MEA share as typed by a person", async () => {
  ownershipSetup([{ ...originalOwner, mea_share: "30.000000" }]); show();
  await openOwnershipEnd(); ownershipDate("2026-06-30"); endOwnership();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("30");
  fireEvent.click(screen.getByRole("button", { name: "+ Eigentum" }));
  expect(screen.getByRole("status")).toHaveTextContent("Neuen Eigentümer ab 01.07.2026");
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "+ Eigentum" }));
  expect(screen.getByLabelText("MEA-Anteil", { exact: true })).toHaveValue("30");
});

it("leaves the action column of the ownership table without a visible heading", async () => {
  ownershipSetup(); show();
  const heading = await screen.findByRole("columnheader", { name: "Aktionen" });
  expect(heading.querySelector(".sr-only")).toHaveTextContent("Aktionen");
  const cell = screen.getByRole("button", { name: "Eigentum beenden" }).closest("td")!;
  expect(cell).toHaveAttribute("data-label", "");
});

it("asks for the owner and the tenant in the words of the field", async () => {
  ownershipSetup(); show();
  fireEvent.click(await screen.findByRole("button", { name: "+ Eigentum" }));
  expect(screen.getByRole("combobox", { name: "Eigentümer *" })).toHaveTextContent("Eigentümer wählen");
  fireEvent.click(screen.getByRole("button", { name: "+ Mietvertrag" }));
  expect(screen.getByRole("combobox", { name: "Mieter *" })).toHaveTextContent("Mieter wählen");
});

it("opens the new lease with no tenant chosen, although there is one to choose", async () => {
  vi.mocked(endpoints.listTenantProfiles).mockResolvedValue([{ id: "tenant", person_id: "person" }] as never);
  show();
  fireEvent.click(await screen.findByRole("button", { name: "+ Mietvertrag" }));
  const tenant = screen.getByRole("combobox", { name: "Mieter *" });
  expect(tenant).toHaveTextContent("Mieter wählen");
  expect(nativeSelect(tenant)).toHaveValue("");
});

it("names a person it may not read in words, never by an identifier", async () => {
  ownershipSetup(); vi.mocked(endpoints.listOwnerProfiles).mockResolvedValue([]); show();
  const row = await screen.findByRole("row", { name: /Name nicht verfügbar/ });
  expect(row).not.toHaveTextContent("seller");
});

it("keeps the way back and the title when the unit cannot be loaded", async () => {
  vi.mocked(endpoints.getUnit).mockRejectedValue(new ApiError(500, "Interner Fehler"));
  show();
  expect(await screen.findByRole("heading", { level: 1, name: "Einheit" })).toBeVisible();
  expect(screen.getByRole("link", { name: /Zum Objekt/ })).toHaveAttribute("href", "/objekte/property");
  expect(screen.getByRole("alert")).toHaveTextContent("Interner Fehler");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(endpoints.getUnit).toHaveBeenCalledTimes(2);
});

it("lets the body of the rent dialogs scroll, not the whole dialog", async () => {
  show();
  for (const [opener, title] of [["Miete ändern ab …", "Miete ändern"], ["Staffelmiete anlegen", "Staffelmiete anlegen"], ["Indexmiete berechnen", "Indexmiete berechnen"]]) {
    const button = await screen.findByRole("button", { name: opener });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    const dialog = await screen.findByRole("dialog", { name: title });
    expect(dialog.className).not.toMatch(/overflow-y-auto|max-h-/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }
});

it("says that the server cannot be reached when an ownership cannot be saved", async () => {
  ownershipSetup(); show();
  fireEvent.click(await screen.findByRole("button", { name: "+ Eigentum" }));
  chooseOwnerAndDate();
  failure = "network";
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});

it("says that the server cannot be reached when the household cannot be loaded", async () => {
  fetchMock.mockImplementation(async (url: string) => {
    if (url.endsWith("/household")) throw new TypeError("Failed to fetch");
    return new Response("[]", { status: 200 });
  });
  vi.mocked(endpoints.getUnitHousehold).mockImplementation(id => api.get(`/api/units/${id}/household`));
  show();
  const household = await screen.findByRole("region", { name: "Personen im Haushalt" });
  expect(await within(household).findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});

it("lets the body of the contract dialogs scroll, not the whole dialog", async () => {
  show();
  for (const [opener, title] of [["Mietvertrag erstellen", "Mietvertrag erstellen"], ["Übergabeprotokoll", "Übergabeprotokoll"]]) {
    fireEvent.click(await screen.findByRole("button", { name: opener }));
    const dialog = await screen.findByRole("dialog", { name: title });
    expect(dialog.className).not.toMatch(/overflow-y-auto|max-h-/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Abbrechen" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }
});

it("shows the action column of the lease list like that of the ownership list", async () => {
  show();
  const lease = (await screen.findByRole("button", { name: "Bearbeiten / beenden" })).closest("table")!;
  expect(within(lease).getByRole("columnheader", { name: "Aktionen" }).querySelector(".sr-only")).toHaveTextContent("Aktionen");
  // At the width of the table both buttons of a lease stand on one line.
  expect(within(lease).getByRole("button", { name: "Bearbeiten / beenden" }).parentElement).toHaveClass("actions", "justify-end", "xl:flex-nowrap");
});

/** jsdom has no `scrollIntoView`: the calls are recorded, each with the element it scrolled. */
function watchScrolls() {
  const scroll = vi.fn();
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, writable: true, value: scroll });
  return scroll;
}
afterEach(() => { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); });

it("puts the buttons of an ownership row at its right edge", async () => {
  ownershipSetup(); show();
  expect((await screen.findByRole("button", { name: "Eigentum beenden" })).parentElement).toHaveClass("actions", "justify-end");
});

it("brings a refused lease amount into view on every press, with the focus on its field", async () => {
  const scroll = watchScrolls();
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten / beenden" }));
  const deposit = screen.getByLabelText("Kaution (EUR)");
  fireEvent.change(deposit, { target: { value: "abc" } });
  const save = screen.getByRole("button", { name: "Speichern" });
  fireEvent.click(save);
  const alert = await screen.findByRole("alert");
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
  expect(deposit).toHaveFocus();
  scroll.mockClear();
  deposit.blur();
  fireEvent.click(save);
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
  expect(deposit).toHaveFocus();
});

it("brings a refused ownership into view", async () => {
  const scroll = watchScrolls();
  ownershipSetup(); show();
  fireEvent.click(await screen.findByRole("button", { name: "+ Eigentum" }));
  chooseOwnerAndDate();
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Überschneidung" }), { status: 409 }));
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  const alert = await screen.findByRole("alert");
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
});

it("leaves the focus alone when a field of an open form is refused before any save", async () => {
  watchScrolls();
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten / beenden" }));
  const end = screen.getByLabelText("Vertragsende", { exact: true });
  const notes = screen.getByLabelText("Notizen");
  end.focus();
  fireEvent.change(end, { target: { value: "31.02.2027" } });
  notes.focus();
  await screen.findByRole("alert");
  expect(notes).toHaveFocus();
});
