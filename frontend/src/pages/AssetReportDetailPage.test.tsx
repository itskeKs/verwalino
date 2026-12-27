import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { chooseOption } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AssetReportDetailPage } from "./AssetReportDetailPage";
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it('shows plain reserve labels and German amounts for every position in a finalized report', async () => {
  const lines = [
    { line_type: 'RESERVE_OPENING', label: 'Erhaltungsruecklage Anfangsbestand', amount: '3000.00' },
    { line_type: 'RESERVE_CONTRIBUTION', label: 'Zufuehrung Erhaltungsruecklage', amount: '1234.56', note: 'Summe der Zufuehrungen im Zeitraum · Nachweis geprüft' },
    { line_type: 'RESERVE_WITHDRAWAL', label: 'Entnahme Erhaltungsruecklage', amount: '0.00' },
    { line_type: 'RESERVE_CLOSING', label: 'Erhaltungsruecklage Endbestand', amount: '4184.56', note: 'Endbestand = Anfangsbestand + Zufuehrungen - Entnahmen' },
    { line_type: 'BANK_BALANCE', label: 'Bankkonto Giro (LAUFEND)', amount: '4234.56', note: 'Stichtagssaldo (Verwalter-Angabe, kein Buchungssaldo)' },
    { line_type: 'RECEIVABLE', label: 'Hausgeld Müller', amount: '100.00' },
    { line_type: 'PAYABLE', label: 'Rechnung Dachreparatur', amount: '250.00' },
    { line_type: 'RESERVE_ADJUSTMENT', label: 'Begründete Rücklagenkorrekturen', amount: '-50.00' },
  ].map((line, index) => ({ ...line, id: String(index) }));
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(
    url === '/api/properties' || url.includes('/bank-accounts') ? []
    : url.endsWith('/reserve-ledger') ? { opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: true, booking_basis: 'CASH' }
    : { id: 'run-1', status: 'finalized', property_id: 'property-1', lines })));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  const table = (await screen.findByRole('heading', { name: 'Vermögensaufstellung' })).parentElement!;
  expect(within(table).getAllByRole('columnheader', { name: 'Erhaltungsrücklage' })).toHaveLength(1);
  for (const [label, amount] of [['Anfangsbestand', '3.000,00 €'], ['Zuführungen', '1.234,56 €'], ['Entnahmen', '0,00 €'], ['Endbestand', '4.184,56 €']]) {
    const cell = within(table).getByText(label, { exact: true });
    expect(within(cell.closest('tr')!).getAllByRole('cell')[1]).toHaveTextContent(amount);
  }
  expect(table).not.toHaveTextContent(/Erhaltungsruecklage|Zufuehrung|RESERVE_/);
  expect(within(table).getByText('Endbestand = Anfangsbestand + Zuführungen - Entnahmen', { exact: true })).toBeInTheDocument();
  expect(within(table).getByText('Summe der Zuführungen im Zeitraum · Nachweis geprüft', { exact: true })).toBeInTheDocument();
  const bank = within(table).getByRole('row', { name: /Bankkonto\s*— Giro \(Laufendes Konto\)/ });
  expect(bank).toHaveTextContent('Stichtagssaldo (Verwalter-Angabe, kein Buchungssaldo)');
  expect(within(bank).getAllByRole('cell')[1]).toHaveTextContent('4.234,56 €');
  for (const [label, amount] of [[/Forderung.*— Hausgeld Müller/, '100,00 €'], [/Verbindlichkeit.*— Rechnung Dachreparatur/, '250,00 €'], [/Begründete Rücklagenkorrekturen/, '-50,00 €']] as const) {
    expect(within(within(table).getByRole('row', { name: label })).getAllByRole('cell')[1]).toHaveTextContent(amount);
  }
  expect(within(table).getAllByRole('row').slice(2).map(row => within(row).getAllByRole('cell')[1].textContent?.replace(/\s/g, ' '))).toEqual([
    '3.000,00 €', '1.234,56 €', '0,00 €', '4.184,56 €', '4.234,56 €', '100,00 €', '250,00 €', '-50,00 €',
  ]);
});

it('names a stored bank line by the account and its kind in German, without the code and the doubled word', async () => {
  const lines = [
    { line_type: 'BANK_BALANCE', label: 'Bankkonto Girokonto Lindenallee (LAUFEND)', amount: '1.00' },
    { line_type: 'BANK_BALANCE', label: 'Bankkonto Rücklagenkonto (RUECKLAGE)', amount: '2.00' },
    { line_type: 'BANK_BALANCE', label: 'Bankkonto Mietkaution (KAUTION)', amount: '3.00' },
    { line_type: 'BANK_BALANCE', label: 'Bankkonto Sparkonto (SPAREN)', amount: '4.00' },
    { line_type: 'BANK_BALANCE', label: 'Bankkonto', amount: '5.00' },
  ].map((line, index) => ({ ...line, id: String(index) }));
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(
    url === '/api/properties' || url.includes('/bank-accounts') ? []
    : url.endsWith('/reserve-ledger') ? { opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: true, booking_basis: 'CASH' }
    : { id: 'run-1', status: 'finalized', property_id: 'property-1', lines })));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  const table = (await screen.findByRole('heading', { name: 'Vermögensaufstellung' })).parentElement!;
  const rows = within(table).getAllByRole('row').slice(1).map(row => within(row).getAllByRole('cell')[0].textContent);
  expect(rows).toEqual([
    'Bankkonto — Girokonto Lindenallee (Laufendes Konto)', 'Bankkonto — Rücklagenkonto (Rücklage)', 'Bankkonto — Mietkaution (Kaution)',
    // A kind that this version does not know keeps its stored code; it is not guessed.
    'Bankkonto — Sparkonto (SPAREN)', 'Bankkonto',
  ]);
  expect(table).not.toHaveTextContent(/LAUFEND|RUECKLAGE|KAUTION/);
});

it.each([
  ['999999999999.99', '999.999.999.999,99 €'],
  ['-999999999999.99', '-999.999.999.999,99 €'],
  ['0.01', '0,01 €'],
  ['-0.01', '-0,01 €'],
])('preserves cents when displaying the API amount %s', async (amount, expected) => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(
    url === '/api/properties' || url.includes('/bank-accounts') ? []
    : url.endsWith('/reserve-ledger') ? { opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: true, booking_basis: 'CASH' }
    : { id: 'run-1', status: 'finalized', property_id: 'property-1', lines: [{ id: 'line-1', line_type: 'BANK_BALANCE', label: 'Bankkonto', amount }] })));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  const table = (await screen.findByRole('heading', { name: 'Vermögensaufstellung' })).parentElement!;
  expect(within(within(table).getByRole('row', { name: /^Bankkonto/ })).getAllByRole('cell')[1]).toHaveTextContent(expected);
});

it('names the pending opening balance with the shared loading text and no second full stop', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/reserve-ledger') ? new Promise<Response>(() => {}) : json(
    url === '/api/properties' || url.includes('/bank-accounts') ? []
    : { id: 'run-1', status: 'draft', property_id: 'property-1', lines: [], delete_restriction: null })));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  const sentence = await screen.findByText(/Aktueller Anfangsbestand:/);
  expect(sentence).toHaveTextContent('Aktueller Anfangsbestand: Wird geladen … Geben Sie bei einer Berichtigung');
  expect(sentence.textContent).not.toMatch(/\.\./);
});

it('offers to load a report again when it could not be loaded', async () => {
  let failing = true;
  const requests: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.endsWith('/run-1')) requests.push(url);
    if (url === '/api/properties' || url.includes('/bank-accounts')) return json([]);
    if (url.endsWith('/reserve-ledger')) return json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: true, booking_basis: 'CASH' });
    return failing ? json({ detail: 'Abruf fehlgeschlagen.' }, 503) : json({ id: 'run-1', status: 'finalized', property_id: 'property-1', lines: [] });
  }));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  const retry = await screen.findByRole('button', { name: 'Erneut laden' });
  expect(requests).toHaveLength(1);
  failing = false;
  fireEvent.click(retry);
  expect(await screen.findByRole('link', { name: /Alle Vermögensberichte/ })).toBeInTheDocument();
  expect(requests).toHaveLength(2);
});

it('keeps delete and ledger identities distinct without React console errors', async () => {
  const errors = vi.spyOn(console, 'error');
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(
    url === '/api/properties' || url.includes('/bank-accounts') ? []
    : url.endsWith('/reserve-ledger') ? { opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, booking_basis: 'CASH' }
    : { id: 'run-keys', status: 'draft', property_id: 'property-1', lines: [], delete_restriction: null })));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-keys']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  await screen.findByRole('button', { name: 'Entwurf löschen' });
  expect(errors).not.toHaveBeenCalled();
});

it('refreshes deletion eligibility after saving a reserve opening declaration', async () => {
  let protectedOpening = false;
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/financial-input-coverage' && init?.method === 'POST') {
      protectedOpening = true; return json({ id: 'coverage' }, 201);
    }
    if (url === '/api/properties' || url.includes('/bank-accounts')) return json([]);
    if (url.endsWith('/reserve-ledger')) return json({ entries: [], frozen: false,
      opening_balance: protectedOpening ? '12500.00' : '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', booking_basis: 'CASH' });
    return json({ id: 'run-1', run_type: 'VERMOEGENSBERICHT', status: 'draft', property_id: 'property-1', lines: [],
      delete_restriction: protectedOpening ? { code: 'SETTLEMENT_DELETE_HAS_LEDGER', message: 'Entwürfe mit Rücklagenbuch-Einträgen können nicht gelöscht werden.' } : null });
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  expect(await screen.findByRole('button', { name: 'Entwurf löschen' })).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Rücklage Anfangsbestand'), { target: { value: '12500.00' } });
  fireEvent.change(screen.getByLabelText('Begründung der Rücklagenwerte'), { target: { value: 'Bankbestätigter Anfangsbestand' } });
  fireEvent.change(screen.getByLabelText('Grundlage der Prüfung'), { target: { value: 'Kontostände vollständig geprüft' } });
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button', { name: 'Datengrundlage speichern' }));
  await screen.findByText('Entwürfe mit Rücklagenbuch-Einträgen können nicht gelöscht werden.');
  expect(screen.queryByRole('button', { name: 'Entwurf löschen' })).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByText(/Aktueller Anfangsbestand:/)).toHaveTextContent('12.500,00'));
});

it('confirms an empty draft deletion and returns to the report list', async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'DELETE') return new Response(null, { status: 204 });
    if (url === '/api/properties' || url.includes('/bank-accounts')) return json([]);
    if (url.endsWith('/reserve-ledger')) return json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, booking_basis: 'CASH' });
    return json({ id: 'run-1', run_type: 'VERMOEGENSBERICHT', status: 'draft', property_id: 'property-1', lines: [], delete_restriction: null });
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /><Route path="/vermoegensberichte" element={<p>Berichtsliste</p>} /></Routes></MemoryRouter></ConfirmProvider>);
  fireEvent.click(await screen.findByRole('button', { name: 'Entwurf löschen' }));
  expect(screen.getByRole("dialog")).toHaveTextContent("Diesen leeren Entwurf endgültig löschen?");
  expect(screen.getByRole("dialog")).toHaveAccessibleDescription("Das Löschen kann nicht rückgängig gemacht werden.");
  await confirmInApp("Abbrechen");

  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'DELETE')).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'Entwurf löschen' }));
  await confirmInApp("Löschen bestätigen");
  await screen.findByText('Berichtsliste');
  expect(fetchMock).toHaveBeenCalledWith('/api/weg-settlements/asset-reports/run-1', expect.objectContaining({ method: 'DELETE' }));
});

it('deletes the correction draft of a Vermögensbericht after a question that names the period and opens the corrected report with a notice', async () => {
  const ledger = { opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, booking_basis: 'CASH' };
  const common = { run_type: 'VERMOEGENSBERICHT', property_id: 'property-1', period_start: '2025-01-01', period_end: '2025-12-31', lines: [] };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'DELETE') return new Response(null, { status: 204 });
    if (url === '/api/properties' || url.includes('/bank-accounts')) return json([]);
    if (url.endsWith('/reserve-ledger')) return json(ledger);
    if (url === '/api/weg-settlements/run-0') return json({ ...common, id: 'run-0', status: 'finalized', snapshot_sha256: 'a'.repeat(64), superseded_by_id: null,
      delete_restriction: { code: 'SETTLEMENT_DELETE_NOT_DRAFT', message: 'Nur nicht ersetzte Entwürfe können gelöscht werden.' } });
    return json({ ...common, id: 'run-1', status: 'draft', corrected_run_id: 'run-0', delete_restriction: null });
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<ConfirmProvider><MemoryRouter initialEntries={['/vermoegensberichte/run-1']}><Routes><Route path="/vermoegensberichte/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  fireEvent.click(await screen.findByRole('button', { name: 'Entwurf löschen' }));
  expect(screen.getByRole("dialog")).toHaveTextContent('Den Korrekturentwurf des Vermögensberichts 01.01.2025 bis 31.12.2025 löschen? Der finalisierte Vermögensbericht 01.01.2025 bis 31.12.2025 bleibt unverändert.');
  await confirmInApp("Abbrechen");

  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'DELETE')).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'Entwurf löschen' }));
  await confirmInApp("Löschen bestätigen");
  expect(await screen.findByText('Der Korrekturentwurf wurde gelöscht.')).toBeVisible();
  expect(fetchMock).toHaveBeenCalledWith('/api/weg-settlements/asset-reports/run-1', expect.objectContaining({ method: 'DELETE' }));
  expect(screen.queryByRole('button', { name: 'Entwurf löschen' })).toBeNull();
  expect(await screen.findByRole('button', { name: 'Korrekturentwurf anlegen' })).toBeVisible();
});

it('shows the German deletion refusal and hides the action for a booked draft', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(
    url === '/api/properties' || url.includes('/bank-accounts') ? []
    : url.endsWith('/reserve-ledger') ? { opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, booking_basis: 'CASH' }
    : { id: 'run-1', run_type: 'VERMOEGENSBERICHT', status: 'draft', property_id: 'property-1', lines: [], delete_restriction: {
      code: 'SETTLEMENT_DELETE_HAS_BOOKINGS', message: 'Entwürfe mit Buchungen können nicht gelöscht werden.' } })));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  await screen.findByText('Entwürfe mit Buchungen können nicht gelöscht werden.');
  expect(screen.queryByRole('button', { name: 'Entwurf löschen' })).not.toBeInTheDocument();
});

async function showDraftReport() {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/reserve-ledger')) return json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, overdrawn: false });
    if (url === "/api/properties") return json([{ id: "property-1", name: "Synthetic house" }]);
    if (url.startsWith("/api/bank-accounts")) return json([{ id: "bank-1", label: "Giro", account_type: "LAUFEND" }]);
    if (init?.method === "POST") {
      bodies.push(JSON.parse(init.body as string));
      return json({ id: "run-1", status: "draft", property_id: "property-1", period_end: "2025-12-31", engine_version: "test", lines: [] });
    }
    return json({ id: "run-1", status: "draft", property_id: "property-1", period_end: "2025-12-31", engine_version: "test", lines: [] });
  }));
  render(<ConfirmProvider><MemoryRouter initialEntries={["/report/run-1"]}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  await screen.findByLabelText("Rücklage Anfangsbestand");
  return bodies;
}

it("puts the buttons that add a receivable and a payable in an actions row", async () => {
  await showDraftReport();
  const adders = screen.getAllByRole("button", { name: "+ Position" });
  expect(adders).toHaveLength(2);
  for (const adder of adders) expect(adder.parentElement).toHaveClass("actions");
});

it("sends the German amounts of the reserve, the account and the receivable and payable items as decimals", async () => {
  const bodies = await showDraftReport();
  expect(screen.getByLabelText("Rücklage Anfangsbestand")).toHaveAttribute("placeholder", "700,00");
  fireEvent.change(screen.getByLabelText("Rücklage Anfangsbestand"), { target: { value: "1.250,50" } });
  fireEvent.change(screen.getByLabelText("Kontostand · Giro"), { target: { value: "-3.000,00" } });
  fireEvent.click(screen.getAllByRole("button", { name: "+ Position" })[0]);
  fireEvent.change(screen.getByLabelText("Forderungen · Position 1"), { target: { value: "700,00" } });
  fireEvent.click(screen.getAllByRole("button", { name: "+ Position" })[1]);
  fireEvent.change(screen.getByLabelText("Verbindlichkeiten · Position 1"), { target: { value: "238.00" } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    reserve_opening_balance: "1250.50", bank_balances: [{ balance: "-3000.00" }],
    receivables: [{ amount: "700.00" }], payables: [{ amount: "238.00" }],
  });
});

it.each([
  ["Rücklage Anfangsbestand", "1.250,5x", "Rücklage Anfangsbestand"],
  ["Kontostand · Giro", "abc", "Kontostand · Giro"],
  ["Forderungen · Position 1", "12,345", "Forderungen · Position 1"],
])("keeps %s typed as %j, names the field in German and sends nothing", async (field, typed, named) => {
  const bodies = await showDraftReport();
  fireEvent.click(screen.getAllByRole("button", { name: "+ Position" })[0]);
  fireEvent.change(screen.getByLabelText("Forderungen · Position 1"), { target: { value: "5,00" } });
  fireEvent.change(screen.getByLabelText(field), { target: { value: typed } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(await screen.findByText(new RegExp(`^${named}: Bitte eine Zahl wie 1\\.234,56 mit höchstens zwei Nachkommastellen eingeben\\.$`))).toBeVisible();
  expect(screen.getByLabelText(field)).toHaveValue(typed);
  expect(bodies).toHaveLength(0);
});

it("does not save the confirmed values of an amount that is no amount", async () => {
  const bodies = await showDraftReport();
  fireEvent.change(screen.getByLabelText("Rücklage Anfangsbestand"), { target: { value: "1,2,3" } });
  fireEvent.change(screen.getByLabelText("Grundlage der Prüfung"), { target: { value: "Complete records" } });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "Datengrundlage speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Rücklage Anfangsbestand: Bitte eine Zahl wie 1.234,56");
  expect(bodies).toHaveLength(0);
});

const MISSING_GIRO = "Kontostand · Giro: Bitte den Kontostand zum Stichtag eingeben, bei einem leeren Konto 0,00.";

it("names an account without a Kontostand instead of sending it, and sends an explicitly reviewed zero", async () => {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/reserve-ledger')) return json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, overdrawn: false, booking_basis: 'CASH' });
    if (url === "/api/properties") return json([{ id: "property-1", name: "Synthetic house" }]);
    if (url.startsWith("/api/bank-accounts")) return json([{ id: "bank-1", label: "Giro", account_type: "LAUFEND" }]);
    if (init?.method === "POST") {
      const body = JSON.parse(init.body as string); bodies.push(body);
      return url.endsWith("/compute") ? json({ detail: { code: "financial_inputs_incomplete" } }, 422) : json({ id: "coverage-1" }, 201);
    }
    return json({ id: "run-1", status: "draft", property_id: "property-1", period_end: "2025-12-31", engine_version: "test", lines: [] });
  }));
  render(<ConfirmProvider><MemoryRouter initialEntries={["/report/run-1"]}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  const opening = await screen.findByLabelText("Rücklage Anfangsbestand");
  expect(screen.getByLabelText('Begründung der Rücklagenwerte').closest('.form-grid')).not.toBeNull();
  const bank = screen.getByLabelText("Kontostand · Giro");
  expect(opening).toHaveValue(""); expect(bank).toHaveValue("");
  // An account without a Kontostand is named, not sent as an empty value (#1155).
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(await screen.findByText(MISSING_GIRO)).toBeVisible();
  expect(bodies).toHaveLength(0);
  for (const input of [opening, bank]) {
    fireEvent.change(input, { target: { value: "0.00" } });
  }
  fireEvent.change(screen.getByLabelText("Grundlage der Prüfung"), { target: { value: "Complete records, no movements" } });
  fireEvent.change(screen.getByLabelText('Begründung der Rücklagenwerte'), { target: { value: 'Geprüfter Nullbestand' } });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "Datengrundlage speichern" }));
  await screen.findByRole("status");
  expect(bodies[0]).toMatchObject({ values: { reserve_opening_balance: "0.00", bank_balances: [{ balance: "0.00" }], receivables: [], payables: [] }, confirmed_complete: true });
  expect(bodies[0].values).toEqual({
    reserve_opening_balance: "0.00", reserve_override_reason: "Geprüfter Nullbestand",
    bank_balances: [{ bank_account_id: "bank-1", label: "Giro", account_type: "LAUFEND", balance: "0.00" }],
    receivables: [], payables: [],
  });
});


it('does not offer editable derived reserve totals', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url.endsWith('/reserve-ledger')
    ? { opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, booking_basis: 'CASH' }
    : url === '/api/properties' || url.includes('/bank-accounts') || url.includes('/persons') || url.includes('/owner-profiles') ? []
    : { id: 'run-1', property_id: 'property-1', status: 'draft', lines: [], engine_version: 'test' })));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  await screen.findByLabelText('Rücklage Anfangsbestand');
  expect(screen.queryByLabelText('Rücklage Zuführung')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Rücklage Entnahmen')).not.toBeInTheDocument();
});

it('refetches the computation table after a reserve correction', async () => {
  let corrected = false;
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') { corrected = true; return json({ id: 'correction' }, 201); }
    if (url.endsWith('/reserve-ledger')) return json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, booking_basis: 'CASH' });
    if (url === '/api/properties' || url.includes('/bank-accounts')) return json([]);
    return json({ id: 'run-1', property_id: 'property-1', status: 'draft', engine_version: 'test', lines: corrected ? [] : [
      { id: 'line', line_type: 'RESERVE_OPENING', label: 'Vorheriger Anfangsbestand', amount: '0.00' },
    ] });
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  await screen.findByRole('heading', { name: 'Vermögensaufstellung' });
  // The panel renders after the ledger loads; wait instead of reading it synchronously.
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), 'OPENING');
  fireEvent.change(screen.getByLabelText(/^(Betrag|Korrigierter Anfangsbestand)/), { target: { value: '500,00' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Bankunterlagen geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url === '/api/weg-settlements/run-1')).toHaveLength(2));
  expect(screen.queryByRole('heading', { name: 'Vermögensaufstellung' })).not.toBeInTheDocument();
});

it('shows the frozen report addressee and the reporting date', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(
    url === '/api/properties' || url.includes('/bank-accounts') ? []
    : url.endsWith('/reserve-ledger') ? { opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: true, booking_basis: 'CASH' }
    : { id: 'run-1', status: 'finalized', property_id: 'property-1', lines: [], addressees: [
      { unit_id: 'unit-2', unit_number: '2', owner_profile_id: 'lena', owner_name: 'Lena Roth', key_date: '2026-12-31' }] })));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  const recipients = await screen.findByRole('region', { name: 'Dokumentempfänger' });
  expect(recipients).toHaveTextContent('Einheit 2: Lena Roth');
  expect(recipients).toHaveTextContent('Eigentümer am 31.12.2026');
});

const REFUSAL_TEXT = 'Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis 31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht schon jetzt.';

const YEAR_BEFORE = { code: 'weg_previous_year_correction_draft', previous_period_start: '2025-01-01', previous_period_end: '2025-12-31' };
const OWN_PERIOD = { code: 'weg_period_correction_draft', period_start: '2025-01-01', period_end: '2025-12-31' };

function refusedFinalization(draft: Record<string, unknown> | 'unreadable', refused: Record<string, string> = YEAR_BEFORE) {
  const refusal = { detail: { ...refused, message: REFUSAL_TEXT, correction_draft_id: 'draft-2025' } };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/weg-settlements/asset-reports/run-1/finalize') return json(refusal, 409);
    if (url === '/api/weg-settlements/draft-2025') return draft === 'unreadable' ? json({ detail: 'nicht gefunden' }, 404) : json(draft);
    if (url.endsWith('/reserve-ledger')) return json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, booking_basis: 'CASH' });
    if (url === '/api/properties' || url.includes('/bank-accounts')) return json([]);
    if (url.startsWith('/api/financial-input-coverage')) return json({ items: [], next_cursor: null });
    return json({ id: 'run-1', property_id: 'property-1', status: 'draft', run_type: 'VERMOEGENSBERICHT', engine_version: 'test', lines: [] });
  }));
  render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
}

it.each([
  ['a Jahresabrechnung', 'WEG_JAHRESABRECHNUNG', '/weg-abrechnungen/draft-2025'],
  ['a Vermögensbericht', 'VERMOEGENSBERICHT', '/vermoegensberichte/draft-2025'],
])('shows the refusal of a finalization and opens the correction draft of the year before, %s (#1117)', async (_name, runType, path) => {
  refusedFinalization({ id: 'draft-2025', run_type: runType, status: 'draft', property_id: 'property-1', lines: [] });
  fireEvent.click(await screen.findByRole('button', { name: 'Finalisieren' }));
  await confirmInApp("Finalisieren");
  const failure = (await screen.findByText(REFUSAL_TEXT)).closest('div')!;
  expect(failure).toHaveTextContent('Fehler:');
  expect(await within(failure).findByRole('link', { name: 'Korrekturentwurf öffnen' })).toHaveAttribute('href', path);
});

it('shows the refusal of a finalization and opens the correction draft of the Jahresabrechnung of its own period (#1139)', async () => {
  refusedFinalization({ id: 'draft-2025', run_type: 'WEG_JAHRESABRECHNUNG', status: 'draft', property_id: 'property-1', lines: [] }, OWN_PERIOD);
  fireEvent.click(await screen.findByRole('button', { name: 'Finalisieren' }));
  await confirmInApp("Finalisieren");
  const failure = (await screen.findByText(REFUSAL_TEXT)).closest('div')!;
  expect(failure).toHaveTextContent('Fehler:');
  expect(await within(failure).findByRole('link', { name: 'Korrekturentwurf öffnen' })).toHaveAttribute('href', '/weg-abrechnungen/draft-2025');
});

it('shows the refusal of its own period without a link when the correction draft cannot be read (#1139)', async () => {
  refusedFinalization('unreadable', OWN_PERIOD);
  fireEvent.click(await screen.findByRole('button', { name: 'Finalisieren' }));
  await confirmInApp("Finalisieren");
  await screen.findByText(REFUSAL_TEXT);
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url]) => url === '/api/weg-settlements/draft-2025')).toBe(true));
  expect(screen.queryByRole('link', { name: 'Korrekturentwurf öffnen' })).not.toBeInTheDocument();
});

it('shows the refusal without a link when the correction draft cannot be read (#1117)', async () => {
  refusedFinalization('unreadable');
  fireEvent.click(await screen.findByRole('button', { name: 'Finalisieren' }));
  await confirmInApp("Finalisieren");
  await screen.findByText(REFUSAL_TEXT);
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url]) => url === '/api/weg-settlements/draft-2025')).toBe(true));
  expect(screen.queryByRole('link', { name: 'Korrekturentwurf öffnen' })).not.toBeInTheDocument();
});

// The Kontostand of a draft comes back with the draft (#1155): stored exactly (no float), shown in German notation, empty when never entered.
const ACCOUNTS = [
  { id: "bank-1", label: "Giro", account_type: "LAUFEND" },
  { id: "bank-2", label: "Rücklage", account_type: "RUECKLAGE" },
  { id: "bank-3", label: "Festgeld", account_type: "RUECKLAGE" },
  { id: "bank-4", label: "Tagesgeld", account_type: "RUECKLAGE" },
];

async function reloadDraft(saved: { bank_account_id: string; balance: string }[] | undefined, accounts = ACCOUNTS) {
  const bodies: { url: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/reserve-ledger")) return json({ opening_balance: "0.00", contributions_total: "0.00", withdrawals_total: "0.00", overrides_total: "0.00", closing_balance: "0.00", planned_contributions_total: "0.00", entries: [], frozen: false, overdrawn: false, booking_basis: "CASH" });
    if (url === "/api/properties") return json([{ id: "property-1", name: "Synthetic house" }]);
    if (url.startsWith("/api/bank-accounts")) return json(accounts);
    if (init?.method === "POST") { bodies.push({ url, body: JSON.parse(init.body as string) }); return json({ id: "run-1", status: "draft", property_id: "property-1", run_type: "VERMOEGENSBERICHT", period_end: "2025-12-31", engine_version: "test", lines: [] }); }
    return json({ id: "run-1", status: "draft", property_id: "property-1", run_type: "VERMOEGENSBERICHT", period_end: "2025-12-31", engine_version: "test", lines: [], ...(saved ? { saved_bank_balances: saved } : {}) });
  }));
  render(<ConfirmProvider><MemoryRouter initialEntries={["/report/run-1"]}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  await screen.findByLabelText("Rücklage Anfangsbestand");
  return bodies;
}

const SAVED = [
  { bank_account_id: "bank-1", balance: "12345.67" },
  { bank_account_id: "bank-2", balance: "0" },
  { bank_account_id: "bank-3", balance: "-250" },
];

it("shows the saved Kontostand of every account after a reload, 0,00 and a negative balance included, and nothing for an account never entered", async () => {
  await reloadDraft(SAVED);
  expect(screen.getByLabelText("Kontostand · Giro")).toHaveValue("12.345,67");
  expect(screen.getByLabelText("Kontostand · Rücklage")).toHaveValue("0,00");
  expect(screen.getByLabelText("Kontostand · Festgeld")).toHaveValue("-250,00");
  expect(screen.getByLabelText("Kontostand · Tagesgeld")).toHaveValue("");
});

it("sends the saved Kontostand unchanged when the reloaded draft is calculated", async () => {
  const bodies = await reloadDraft(SAVED);
  fireEvent.change(screen.getByLabelText("Kontostand · Tagesgeld"), { target: { value: "1,50" } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0].url).toBe("/api/weg-settlements/asset-reports/run-1/compute");
  expect((bodies[0].body.bank_balances as { bank_account_id: string; balance: string }[]).map(b => [b.bank_account_id, b.balance])).toEqual([
    ["bank-1", "12345.67"], ["bank-2", "0.00"], ["bank-3", "-250.00"], ["bank-4", "1.50"],
  ]);
});

it("shows every account empty for a draft that has no saved Kontostand", async () => {
  await reloadDraft(undefined);
  for (const account of ACCOUNTS) expect(screen.getByLabelText(`Kontostand · ${account.label}`)).toHaveValue("");
  expect(screen.getByLabelText("Kontostand · Giro")).toHaveAttribute("placeholder", "Unbekannt");
  // The label is a grid: a long account name stays one item of it.
  expect(screen.getByLabelText("Kontostand · Giro").closest("label")!.firstElementChild).toHaveTextContent("Kontostand · Giro");
});

it.each(["Berechnen", "Finalisieren"])("names the account without a Kontostand at its field when %s is pressed and sends nothing", async (action) => {
  const bodies = await reloadDraft(SAVED.slice(0, 2));
  fireEvent.click(screen.getByRole("button", { name: action }));
  const message = "Kontostand · Festgeld: Bitte den Kontostand zum Stichtag eingeben, bei einem leeren Konto 0,00.";
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.getByLabelText("Kontostand · Festgeld")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByLabelText("Kontostand · Festgeld")).toHaveAccessibleDescription(message);
  expect(screen.getByLabelText("Kontostand · Giro")).not.toHaveAttribute("aria-invalid", "true");
  expect(bodies).toHaveLength(0);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Kontostand · Festgeld"), { target: { value: "0,00" } });
  expect(screen.queryByText(message)).not.toBeInTheDocument();
});

it("does not save the Datengrundlage while an account has no Kontostand", async () => {
  const bodies = await reloadDraft(SAVED.slice(0, 1));
  fireEvent.change(screen.getByLabelText("Grundlage der Prüfung"), { target: { value: "Kontoauszüge geprüft" } });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "Datengrundlage speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Kontostand · Rücklage: Bitte den Kontostand zum Stichtag eingeben");
  expect(bodies).toHaveLength(0);
});

const page = () => render(<ConfirmProvider><MemoryRouter initialEntries={['/report/run-1']}><Routes><Route path="/report/:runId" element={<AssetReportDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);

it('keeps the title and the way back around a lost read and names the unreachable server', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
  page();
  expect(await screen.findByRole('alert')).toHaveTextContent('Der Server ist nicht erreichbar.');
  expect(screen.getByRole('heading', { level: 1, name: 'Vermögensbericht' })).toBeVisible();
  expect(screen.getByRole('link', { name: '← Alle Vermögensberichte' })).toHaveAttribute('href', '/vermoegensberichte');
  expect(screen.getByRole('button', { name: 'Erneut laden' })).toBeEnabled();
});

it('says in German that a calculation could not reach the server, breaks long free text and names an unknown status', async () => {
  const name = 'N'.repeat(60), note = 'h'.repeat(60);
  const run = { id: 'run-1', status: 'draft', property_id: 'property-1', lines: [{ id: '1', line_type: 'RECEIVABLE', label: name, note, amount: '1.00' }] };
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'POST') throw new TypeError('Failed to fetch');
    if (url === '/api/properties') return json([{ id: 'property-1', name }]);
    if (url.includes('/bank-accounts')) return json([]);
    if (url.endsWith('/reserve-ledger')) return json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, booking_basis: 'CASH' });
    return json(run);
  }));
  const view = page();
  await screen.findByRole('heading', { name: 'Vermögensaufstellung' });
  expect(Array.from(view.container.querySelectorAll('.data-table .breakable-token'), token => token.textContent)).toEqual([name, name, note]);
  fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('Der Server ist nicht erreichbar.');
  expect(alert).not.toHaveTextContent('Failed to fetch');
  cleanup();
  run.status = 'archived';
  page();
  expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent('Unbekannter Status');
});
