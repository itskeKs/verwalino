import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { wegReviewError } from '../lib/wegSettlementContext';
import { ReserveLedgerPanel } from './ReserveLedgerPanel';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it('keeps distinct monthly plan rows with the same source id free of React key warnings', async () => {
  const errors = vi.spyOn(console, 'error');
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { id: 'plan-line-1', kind: 'PLANNED', date: '2025-01-01', amount: '250.00', owner_name: 'Änne Groß' },
    { id: 'plan-line-1', kind: 'PLANNED', date: '2025-02-01', amount: '250.00', owner_name: 'Änne Groß' },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  await screen.findByText('01.02.2025');
  expect(errors).not.toHaveBeenCalled();
});

it('distinguishes withdrawal corrections from funded cash and links readable evidence', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { kind: 'CONTRIBUTION', date: '2025-01-15', amount: '1000.00', payment_id: 'payment-1',
      payment_note: 'Hausgeld Januar', owner_name: 'Änne Groß mit langem Familiennamen' },
    { kind: 'WITHDRAWAL', date: '2025-02-01', amount: '1200.00', payment_id: 'payout-1',
      payment_note: 'Gartenrechnung', cost_entry_id: 'cost-1', cost_document_number: 'RE-2025-123456789',
      register_entry_id: 'register-1', register_sequence_number: 42 },
    { kind: 'OVERRIDE', component: 'WITHDRAWAL', date: '2025-02-02', amount: '-1.00', reason: 'Entnahme berichtigt' },
    { kind: 'LATE_CASH', component: 'WITHDRAWAL', date: '2024-12-31', amount: '-100.00', payment_id: 'late-payout' },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  expect(await screen.findByText('Eigentümer: Änne Groß mit langem Familiennamen')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Zahlung: Hausgeld Januar' })).toHaveAttribute('href', '/zahlungen/payment-1');
  expect(screen.getByRole('link', { name: 'Kostenbeleg: RE-2025-123456789' })).toHaveAttribute('href', '/kosten/cost-1');
  expect(screen.getByRole('link', { name: 'Beschluss Nr. 42' })).toHaveAttribute('href', '/beschluss-sammlung?property_id=property-1#beschluss-register-1');
  expect(screen.getByText('Finanzierte Entnahme')).toBeInTheDocument();
  expect(screen.getByText('Begründete Korrektur · Entnahmekorrektur')).toBeInTheDocument();
  expect(screen.getByText('Nachträgliche Buchungen zum abgeschlossenen Jahr · Finanzierte Entnahme')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur erfassen' }));
  expect(screen.getByRole('option', { hidden: true, name: 'Entnahmekorrektur' })).toHaveValue('WITHDRAWAL');
});

it('shows late closed-year cash separately with its original value date', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, late_cash_total: '999.00', closing_balance: '21999.00',
    entries: [{ kind: 'LATE_CASH', component: 'CONTRIBUTION', date: '2025-12-31', amount: '999.00', payment_id: 'late-payment' }] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  await screen.findByText('31.12.2025');
  expect(screen.getAllByText(/Nachträgliche Buchungen zum abgeschlossenen Jahr/)).toHaveLength(2);
  expect(screen.getByText(/21\.999,00/)).toBeInTheDocument();
});
const ledger = { opening_balance: '20000.00', contributions_total: '1000.00', withdrawals_total: '0.00',
  overrides_total: '0.00', closing_balance: '21000.00', planned_contributions_total: '6000.00',
  overdrawn: false, frozen: false, booking_basis: 'CASH', entries: [
    { kind: 'CONTRIBUTION', date: '2025-01-15', amount: '1000.00', payment_id: 'payment-1' },
  ] };
const sourceJson = (url: string, fallback: unknown) => json(url.includes('cost-entries') ? [{ id: 'cost-1', document_number: 'RE-1', gross_amount: '1200.00', status: 'confirmed', superseded_by_id: null }]
  : url.includes('/meetings/register/') ? [{ id: 'register-1', sequence_number: 1, wording: 'Reparatur', result: 'ANGENOMMEN' }] : fallback);
async function chooseEvidence() {
  const cost = await screen.findByLabelText('Bestätigter Kostenbeleg *');
  await waitFor(() => expect(cost).not.toBeDisabled());
  chooseOption(cost, 'cost-1');
  chooseOption(screen.getByLabelText('Beschluss-Sammlung *'), 'register-1');
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

it.each(['Korrektur erfassen', 'Korrektur ändern / löschen'])('warns against personal data below the reason in %s', async action => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { id: 'correction-1', kind: 'OVERRIDE', component: 'CONTRIBUTION', date: '2025-12-31',
      amount: '300.00', can_take_back: true, current_amount: '300.00', unit_id: 'unit-3', unit_number: 'Einheit 3', reason: 'Hausgeld abgeglichen' },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: action }));
  const dialog = within(screen.getByRole('dialog'));
  const reason = dialog.getByLabelText('Begründung *', { exact: true });
  const hint = dialog.getByText('Bitte keine personenbezogenen Daten eintragen.');
  expect(hint).toBeVisible();
  expect(reason).toHaveAccessibleDescription(hint.textContent!);
  expect(reason.closest('label')?.nextElementSibling).toBe(hint);
  expect(reason).toHaveAttribute('maxlength', '2000');
});

it.each(['Korrektur erfassen', 'Korrektur ändern / löschen', 'Korrektur zurücknehmen'])('scrolls the focused field into view in %s', async action => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { id: 'reduction', kind: 'OVERRIDE', component: 'CONTRIBUTION', date: '2025-12-31',
      amount: '300.00', can_take_back: true, current_amount: '300.00', unit_id: 'unit-3', unit_number: 'Einheit 3' },
    { id: 'withdrawal', kind: 'OVERRIDE', component: 'WITHDRAWAL', date: '2025-12-31',
      amount: '100.00', can_take_back: true },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: action }));
  const reason = within(screen.getByRole('dialog')).getByLabelText('Begründung *', { exact: true });
  const scrollIntoView = vi.fn();
  reason.scrollIntoView = scrollIntoView;
  fireEvent.focus(reason);
  expect(scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
});

it('shows unassigned Hausgeld at its full amount and saves an audited payment assignment', async () => {
  let assigned = false;
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === 'POST') { assigned = true; return json({ id: 'assignment-1' }, 201); }
    return sourceJson(_url, assigned ? ledger : { ...ledger, unlinked_payment_ids: ['unknown-cash'],
      entries: [{ kind: 'UNASSIGNED', date: '2025-08-05', amount: '1300.00', payment_id: 'unknown-cash' }] });
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  await screen.findByText('Ohne Planbezug');
  expect(screen.getByRole('note')).toHaveTextContent('Planbezug');
  expect(screen.getByText(/1\.300,00/, { selector: 'td' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), 'PAYMENT_ASSIGNMENT');
  chooseOption(screen.getByLabelText('Zahlung ohne Planbezug'), 'unknown-cash');
  fireEvent.change(screen.getByLabelText('Betrag *'), { target: { value: '600,00' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Beleg und Einheit geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: /^Speichern$/ }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({
    body: JSON.stringify({ component: 'CONTRIBUTION', amount: '600.00', reason: 'Beleg und Einheit geprüft', payment_id: 'unknown-cash' }),
  })));
  await waitFor(() => expect(screen.queryByText('Ohne Planbezug')).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur erfassen' }));
  expect(nativeSelect(screen.getByLabelText('Einheit *'))).toBeRequired();
});

it('separates cash from planning and saves a reasoned signed correction', async () => {
  const changed = vi.fn();
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ id: 'override-1' }, 201) : sourceJson(_url, ledger));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={changed} />);
  await screen.findByText(/21\.000,00/);
  expect(screen.getByText('Geplante Zuführung (Soll)')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur erfassen' }));
  await chooseEvidence();
  fireEvent.change(screen.getByLabelText('Betrag *'), { target: { value: '-12,34' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Berichtigter Zinsabschluss' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!;
  expect(JSON.parse(call[1]!.body as string)).toEqual({ component: 'ADJUSTMENT', amount: '-12.34', reason: 'Berichtigter Zinsabschluss', cost_entry_id: 'cost-1', register_entry_id: 'register-1' });
});

it('keeps the reason and amount after refusal and flags an overdrawn balance', async () => {
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ detail: { code: 'RESERVE_PERIOD_FINALIZED', message: 'Die Rücklage ist finalisiert.' } }, 409) : sourceJson(_url, { ...ledger, overdrawn: true, closing_balance: '-1.00' })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  await screen.findByText(/Rücklage ist überzogen/);
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur erfassen' }));
  await chooseEvidence();
  fireEvent.change(screen.getByLabelText('Betrag *'), { target: { value: '1' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Beleg geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await screen.findByText('Die Rücklage ist finalisiert.');
  expect(screen.getByLabelText('Begründung *')).toHaveValue('Beleg geprüft');
});

it('keeps the finalized correction control disabled with its German reason', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, frozen: true })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="finalized" onChanged={() => {}} />);
  await screen.findByText(/Finalisierter Rücklagenstand/);
  expect(screen.getByRole('button', { name: 'Korrektur erfassen' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Korrektur erfassen' })).toHaveAccessibleDescription('Die Rücklage dieses Zeitraums ist finalisiert.');
});

it('does not call a computed draft a finalized snapshot when its ledger is frozen', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, frozen: true })));
  const view = render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" refreshKey={0} onChanged={() => {}} />);
  await screen.findByText(/21\.000,00/);
  view.rerender(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" refreshKey={1} onChanged={() => {}} />);
  await screen.findByText(/21\.000,00/);
  expect(screen.queryByText(/Finalisierter Rücklagenstand/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Korrektur erfassen' })).toBeDisabled();
});

it.each([['20500,00', '+500,00', '20500.00'], ['19.700,00', '-300,00', '19700.00']])('sends opening total %s and the seen opening while previewing the difference', async (total, preview, normalized) => {
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST' ? json({ id: 'opening-1' }, 201) : json(ledger));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), 'OPENING');
  expect(screen.getByRole('option', { hidden: true, name: 'Anfangsbestand korrigieren' })).toHaveValue('OPENING');
  expect(screen.getByRole('dialog')).toHaveAccessibleName('Anfangsbestand korrigieren');
  const input = screen.getByLabelText('Korrigierter Anfangsbestand (gesamt) *');
  expect(input).toHaveValue('20.000,00');
  expect(screen.getByText(/Differenz:/)).toHaveTextContent('Differenz: 0,00');
  fireEvent.change(input, { target: { value: total } });
  expect(screen.getByText(/Differenz:/)).toHaveTextContent(`Differenz: ${preview}`);
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Bankunterlagen geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ body: JSON.stringify({
    component: 'OPENING', corrected_opening_balance: normalized, reason: 'Bankunterlagen geprüft', expected_opening_balance: '20000.00',
  }) })));
});

it('uses the app German message instead of native validation for empty correction inputs', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => sourceJson(url, ledger)));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  expect(screen.getByRole('button', { name: 'Speichern' }).closest('form')).toHaveAttribute('novalidate');
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Betrag: Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.');
  fireEvent.change(screen.getByLabelText('Betrag *'), { target: { value: '5,00' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Bitte begründen Sie die Rücklagenkorrektur.');
});

it('scrolls the refusal of the correction dialog into view, each time Speichern is pressed', async () => {
  const scroll = vi.fn();
  vi.stubGlobal('fetch', vi.fn(async (url: string) => sourceJson(url, ledger)));
  Object.defineProperty(Element.prototype, 'scrollIntoView', { configurable: true, writable: true, value: scroll });
  try {
    render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
    for (let press = 0; press < 2; press++) {
      scroll.mockClear();
      fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent('Betrag: Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.');
      // The same refusal again: the notice stays mounted, and still comes into view.
      await waitFor(() => expect(scroll.mock.contexts.some(box => (box as Element).contains(alert))).toBe(true));
    }
  } finally { Reflect.deleteProperty(Element.prototype, 'scrollIntoView'); }
});

it.each([['1.234,56', '1234.56'], ['1234,5', '1234.50'], ['1234.56', '1234.56'], ['-1.234,56', '-1234.56']])('sends the typed correction amount %s as %s', async (typed, sent) => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => init?.method === 'POST' ? json({ id: 'override-1' }, 201) : sourceJson(url, ledger));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  await chooseEvidence();
  fireEvent.change(screen.getByLabelText('Betrag *'), { target: { value: typed } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Beleg geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await waitFor(() => expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true));
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!;
  expect(JSON.parse(post[1]!.body as string)).toEqual(expect.objectContaining({ amount: sent }));
});

it.each(['1.234', 'abc', '12,345', '1,234.56'])('refuses the correction amount %s with a message that names the field and sends nothing', async typed => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => init?.method === 'POST' ? json({ id: 'override-1' }, 201) : sourceJson(url, ledger));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  await chooseEvidence();
  fireEvent.change(screen.getByLabelText('Betrag *'), { target: { value: typed } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Beleg geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Betrag: Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.');
  expect(screen.getByLabelText('Betrag *')).toHaveValue(typed);
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
});

it('names the opening balance when its typed total is refused', async () => {
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST' ? json({ id: 'opening-1' }, 201) : json(ledger)));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), 'OPENING');
  fireEvent.change(screen.getByLabelText('Korrigierter Anfangsbestand (gesamt) *'), { target: { value: '20.500' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Bankunterlagen geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Korrigierter Anfangsbestand (gesamt): Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.');
});

it('opens a stored correction of a thousand or more in German notation and sends the typed reduction as a decimal', async () => {
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST' ? json({ id: 'reversal-1' }, 201) : json({ ...ledger, entries: [
    { id: 'correction-1', kind: 'OVERRIDE', component: 'CONTRIBUTION', date: '2025-12-31', amount: '2000.00', can_take_back: true, current_amount: '1250.50', unit_id: 'unit-1', unit_number: '1', reason: 'Hausgeld geprüft' },
  ] }));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur ändern / löschen' }));
  expect(screen.getByLabelText('Verbleibender Korrekturbetrag *')).toHaveValue('1.250,50');
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Hausgeld abgeglichen' } });
  fireEvent.change(screen.getByLabelText('Verbleibender Korrekturbetrag *'), { target: { value: '1.200,00' } });
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur speichern' }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(expect.stringMatching(/\/reduce$/), expect.objectContaining({ body: JSON.stringify({ reduced_to: '1200.00', reason: 'Hausgeld abgeglichen' }) })));
});

it('refuses a reduction without the decimal comma, names the field and sends nothing', async () => {
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST' ? json({ id: 'reversal-1' }, 201) : json({ ...ledger, entries: [
    { id: 'correction-1', kind: 'OVERRIDE', component: 'CONTRIBUTION', date: '2025-12-31', amount: '2000.00', can_take_back: true, current_amount: '1250.50', unit_id: 'unit-1', unit_number: '1', reason: 'Hausgeld geprüft' },
  ] }));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur ändern / löschen' }));
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Hausgeld abgeglichen' } });
  fireEvent.change(screen.getByLabelText('Verbleibender Korrekturbetrag *'), { target: { value: '1.200' } });
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Verbleibender Korrekturbetrag: Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.');
  expect(screen.getByLabelText('Verbleibender Korrekturbetrag *')).toHaveValue('1.200');
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
});


it('requires cost and resolution for typed withdrawal corrections', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url.includes('reserve-ledger') ? ledger : [])));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), 'WITHDRAWAL');
  expect(nativeSelect(await screen.findByLabelText('Bestätigter Kostenbeleg *'))).toBeRequired();
  expect(nativeSelect(screen.getByLabelText('Beschluss-Sammlung *'))).toBeRequired();
  expect(screen.queryByLabelText('Gebuchte Auszahlung *')).not.toBeInTheDocument();
});

it('filters funding evidence and retains selected values after sources become invalid', async () => {
  let invalid = false;
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url.includes('cost-entries') ? [
    { id: 'cost-1', status: 'confirmed', superseded_by_id: invalid ? 'cost-2' : null, document_number: 'RE-1', gross_amount: '4000.00' },
    { id: 'cost-old', status: 'confirmed', superseded_by_id: 'cost-1', document_number: 'Alt', gross_amount: '4000.00' },
    { id: 'cost-draft', status: 'draft', document_number: 'Entwurf', gross_amount: '4000.00' },
  ] : url.includes('/meetings/register/') ? [
    { id: 'register-1', result: invalid ? 'ABGELEHNT' : 'ANGENOMMEN', sequence_number: 1, wording: 'Reparatur' },
    { id: 'register-rejected', result: 'ABGELEHNT', sequence_number: 2, wording: 'Abgelehnt' },
  ] : url.includes('/payments') ? [] : ledger)));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), 'FUNDING');
  const cost = await screen.findByLabelText('Bestätigter Kostenbeleg *');
  const register = screen.getByLabelText('Beschluss-Sammlung *');
  expect(within(nativeSelect(cost)).getAllByRole('option', { hidden: true }).map(row => row.getAttribute('value'))).toEqual(['', 'cost-1']);
  expect(within(nativeSelect(register)).getAllByRole('option', { hidden: true }).map(row => row.getAttribute('value'))).toEqual(['', 'register-1']);
  chooseOption(cost, 'cost-1');
  chooseOption(register, 'register-1');
  fireEvent.click(screen.getByRole('button', { name: 'Abbrechen' }));
  invalid = true;
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur erfassen' }));
  const retained = await screen.findByLabelText('Bestätigter Kostenbeleg *');
  expect(nativeSelect(retained)).toHaveValue('cost-1');
  expect(nativeSelect(screen.getByLabelText('Beschluss-Sammlung *'))).toHaveValue('register-1');
  expect(within(nativeSelect(retained)).getAllByRole('option', { hidden: true }).map(row => row.getAttribute('value'))).toEqual(['', 'cost-1']);
});


it('requires a unit and reason, shows remaining headroom and retains inputs on refusal', async () => {
  const message = 'Sie können dieser Einheit noch höchstens 1.234,56 € als Zuführung zuordnen.';
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ detail: { code: 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED', message } }, 422)
    : json({ ...ledger, contribution_headroom: [{ unit_id: 'unit-1', unit_number: 'Wohnung Änne Groß mit langem Namen', remaining: '1234.56' }] }));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), 'CONTRIBUTION');
  expect(screen.queryByText('Allgemeine Zuführungskorrektur')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Bestätigter Kostenbeleg *')).not.toBeInTheDocument();
  const unit = await screen.findByLabelText('Einheit *');
  expect(nativeSelect(unit)).toBeRequired();
  chooseOption(unit, 'unit-1');
  expect(screen.getByText(/Noch zuordenbar:/)).toHaveTextContent('1.234,56');
  fireEvent.change(screen.getByLabelText('Betrag *'), { target: { value: '1234,57' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Hausgeld geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(message);
  expect(nativeSelect(unit)).toHaveValue('unit-1');
  expect(screen.getByLabelText('Betrag *')).toHaveValue('1234,57');
  expect(screen.getByLabelText('Begründung *')).toHaveValue('Hausgeld geprüft');
  expect(fetchMock).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ body: JSON.stringify({
    component: 'CONTRIBUTION', amount: '1234.57', reason: 'Hausgeld geprüft', unit_id: 'unit-1',
  }) }));
});

it.each([
  ['ADJUSTMENT', 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', 'Sie können die Entnahmen dieses Kostenbelegs noch um höchstens 1.000,00 € vermindern.'],
  ['WITHDRAWAL', 'RESERVE_PAYOUT_EVIDENCE_REQUIRED', 'Sie können diesem Kostenbeleg noch höchstens 300,00 € als Rücklagenentnahme zuordnen.'],
])('shows the German allowed amount for %s refusals and keeps the evidence', async (component, code, message) => {
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ detail: { code, message } }, 422) : sourceJson(url, ledger)));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), component);
  await chooseEvidence();
  fireEvent.change(screen.getByLabelText('Betrag *'), { target: { value: '1000,01' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Belegte Entnahmen geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(message);
  expect(nativeSelect(screen.getByLabelText('Bestätigter Kostenbeleg *'))).toHaveValue('cost-1');
  expect(nativeSelect(screen.getByLabelText('Beschluss-Sammlung *'))).toHaveValue('register-1');
});


it.each(['reduce', 'delete'])('audits a draft contribution %s with a mandatory reason', async operation => {
  const changed = vi.fn();
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ id: 'reversal-1' }, 201) : json({ ...ledger, entries: [
      { id: 'correction-1', kind: 'OVERRIDE', component: 'CONTRIBUTION', date: '2025-12-31',
        amount: '800.00', can_take_back: true, current_amount: '500.00', unit_id: 'unit-1', unit_number: 'Änne Groß mit langem Namen', reason: 'Hausgeld geprüft' },
    ] }));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={changed} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur ändern / löschen' }));
  expect(screen.getByLabelText('Verbleibender Korrekturbetrag *')).toHaveValue('500,00');
  fireEvent.click(screen.getByRole('button', { name: operation === 'delete' ? 'Korrektur löschen' : 'Korrektur speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Bitte begründen Sie die Rücklagenkorrektur.');
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Hausgeld storniert und abgeglichen' } });
  fireEvent.change(screen.getByLabelText('Verbleibender Korrekturbetrag *'), { target: { value: '200,00' } });
  fireEvent.click(screen.getByRole('button', { name: operation === 'delete' ? 'Korrektur löschen' : 'Korrektur speichern' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(fetchMock).toHaveBeenCalledWith(`/api/weg-settlements/run-1/reserve-ledger/overrides/correction-1/${operation}`,
    expect.objectContaining({ method: 'POST', body: JSON.stringify(operation === 'reduce'
      ? { reduced_to: '200.00', reason: 'Hausgeld storniert und abgeglichen' } : { reason: 'Hausgeld storniert und abgeglichen' }) }));
});

it('hides contribution reduction controls on finalized and reversed entries', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, frozen: true, entries: [
    { id: 'original', kind: 'OVERRIDE', component: 'CONTRIBUTION', date: '2025-12-31', amount: '500.00', current_amount: '500.00', unit_id: 'unit-1' },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="finalized" onChanged={() => {}} />);
  await screen.findByText('Begründete Korrektur · Zuführungskorrektur');
  expect(screen.queryByRole('button', { name: 'Korrektur ändern / löschen' })).not.toBeInTheDocument();
});

it.each(['100.00', '0.00'])('restores a correction from %s with a reason and a new counter-entry', async current => {
  const changed = vi.fn();
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ id: 'restoration' }, 201) : json({ ...ledger, entries: [
      { id: 'original', kind: 'OVERRIDE', component: 'CONTRIBUTION', date: '2025-12-31',
        amount: '300.00', can_take_back: true, current_amount: current, unit_id: 'unit-1', unit_number: '1' },
      { id: 'earlier', kind: 'OVERRIDE', component: 'CONTRIBUTION', date: '2025-12-31',
        amount: '-200.00', reverses_entry_id: 'original', unit_id: 'unit-1' },
    ] }));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={changed} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur ändern / löschen' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('ursprünglichen Betrag');
  fireEvent.change(screen.getByLabelText('Verbleibender Korrekturbetrag *'), { target: { value: '300,00' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Versehentlich verringert' } });
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur speichern' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(fetchMock).toHaveBeenCalledWith('/api/weg-settlements/run-1/reserve-ledger/overrides/original/reduce',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ reduced_to: '300.00', reason: 'Versehentlich verringert' }) }));
});

it('retains the reduced amount and reason after a booked-headroom refusal', async () => {
  const message = 'Sie können für diese Korrektur höchstens 200,00 € beibehalten.';
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ detail: { code: 'RESERVE_CONTRIBUTION_EXCEEDS_BOOKED', message } }, 422)
    : json({ ...ledger, entries: [{ id: 'correction-1', kind: 'OVERRIDE', component: 'CONTRIBUTION',
      date: '2025-12-31', amount: '500.00', can_take_back: true, current_amount: '500.00', unit_id: 'unit-1', unit_number: '1' }] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur ändern / löschen' }));
  fireEvent.change(screen.getByLabelText('Verbleibender Korrekturbetrag *'), { target: { value: '300,00' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Hausgeld abgeglichen' } });
  fireEvent.click(screen.getByRole('button', { name: 'Korrektur speichern' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(message);
  expect(screen.getByLabelText('Verbleibender Korrekturbetrag *')).toHaveValue('300,00');
  expect(screen.getByLabelText('Begründung *')).toHaveValue('Hausgeld abgeglichen');
});

const correction = { kind: 'OVERRIDE', date: '2025-12-31', cost_entry_id: 'cost-1', cost_document_number: 'Dachrinne', register_entry_id: 'register-1' };

it('offers a take-back only on the corrections the draft can take back', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { ...correction, id: 'own-withdrawal', component: 'WITHDRAWAL', amount: '100.00', can_take_back: true, reason: 'Entnahme' },
    { ...correction, id: 'own-adjustment', component: 'ADJUSTMENT', amount: '-50.00', can_take_back: true, reason: 'Versehentlich' },
    { ...correction, id: 'inherited-withdrawal', component: 'WITHDRAWAL', amount: '10.00', can_take_back: false, reason: 'Aus der Abrechnung' },
    { kind: 'OVERRIDE', id: 'inherited-contribution', component: 'CONTRIBUTION', date: '2025-12-31', amount: '500.00', current_amount: '500.00',
      unit_id: 'unit-1', unit_number: '1', can_take_back: false },
    { kind: 'OVERRIDE', id: 'own-contribution', component: 'CONTRIBUTION', date: '2025-12-31', amount: '300.00', current_amount: '300.00',
      unit_id: 'unit-2', unit_number: '2', can_take_back: true },
    { kind: 'OVERRIDE', id: 'opening', component: 'OPENING', date: '2025-01-01', amount: '5.00', can_take_back: false },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  await screen.findByText('Versehentlich');
  expect(screen.getAllByRole('button', { name: 'Korrektur zurücknehmen' })).toHaveLength(2);
  expect(screen.getAllByRole('button', { name: 'Korrektur ändern / löschen' })).toHaveLength(1);
  const row = (text: string) => screen.getByText(text).closest('tr') as HTMLElement;
  expect(within(row('Entnahme')).getByRole('button', { name: 'Korrektur zurücknehmen' })).toBeInTheDocument();
  expect(within(row('Versehentlich')).getByRole('button', { name: 'Korrektur zurücknehmen' })).toBeInTheDocument();
  expect(within(row('Aus der Abrechnung')).queryByRole('button')).not.toBeInTheDocument();
});

it('takes a correction back with a mandatory reason, one counter-entry and the texts of the issue', async () => {
  const changed = vi.fn();
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ id: 'counter-1' }, 201) : json({ ...ledger, entries: [
      { ...correction, id: 'adjustment-1', component: 'ADJUSTMENT', amount: '-50.00', can_take_back: true, reason: 'Fehlerhaft erfasst' }] }));
  vi.stubGlobal('fetch', fetchMock);
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={changed} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur zurücknehmen' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Korrektur zurücknehmen' }));
  expect(dialog.getByText('Die Korrektur bleibt im Rücklagenbuch sichtbar. Eine Gegenbuchung in gleicher Höhe mit Ihrer Begründung hebt sie auf.')).toBeInTheDocument();
  expect(dialog.getByText(/Sonstige Korrektur · -50,00/)).toHaveTextContent('Kostenbeleg: Dachrinne');
  const reason = dialog.getByLabelText('Begründung *', { exact: true });
  const hint = dialog.getByText('Bitte keine personenbezogenen Daten eintragen.');
  expect(reason).toHaveAccessibleDescription(hint.textContent!);
  fireEvent.click(dialog.getByRole('button', { name: 'Zurücknehmen' }));
  expect(await dialog.findByRole('alert')).toHaveTextContent('Bitte begründen Sie die Rücklagenkorrektur.');
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
  fireEvent.change(reason, { target: { value: 'Versehentlich erfasst' } });
  fireEvent.click(dialog.getByRole('button', { name: 'Zurücknehmen' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(fetchMock).toHaveBeenCalledWith('/api/weg-settlements/run-1/reserve-ledger/overrides/adjustment-1/delete',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ reason: 'Versehentlich erfasst' }) }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});

it('shows the sentence of a refused take-back in the dialog and keeps the reason', async () => {
  const message = 'Die Rücknahme ist nicht möglich: Die positiven Korrekturen des Belegs (30,00 €) übersteigen die verbleibenden Entnahmen. Bitte nehmen Sie zuerst diese Korrekturen zurück.';
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ detail: { code: 'RESERVE_ADJUSTMENT_EXCEEDS_WITHDRAWALS', message } }, 422)
    : json({ ...ledger, entries: [{ ...correction, id: 'withdrawal-1', component: 'WITHDRAWAL', amount: '100.00', can_take_back: true }] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur zurücknehmen' }));
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Versehentlich erfasst' } });
  fireEvent.click(screen.getByRole('button', { name: 'Zurücknehmen' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(message);
  expect(screen.getByLabelText('Begründung *')).toHaveValue('Versehentlich erfasst');
  expect(screen.getByRole('dialog', { name: 'Korrektur zurücknehmen' })).toBeInTheDocument();
});

it.each([
  ['Korrektur erfassen', 'Speichern'],
  ['Korrektur ändern / löschen', 'Korrektur speichern'],
  ['Korrektur zurücknehmen', 'Zurücknehmen'],
])('uses the WEG error formatter for a refused correction action %s', async (action, submit) => {
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ detail: 'Forbidden' }, 403)
    : json({ ...ledger, entries: [
      { ...correction, id: 'contribution-1', component: 'CONTRIBUTION', amount: '300.00', current_amount: '300.00', unit_id: 'unit-1', unit_number: '1', can_take_back: true },
      { ...correction, id: 'withdrawal-1', component: 'WITHDRAWAL', amount: '100.00', can_take_back: true },
    ] })));
  const changed = vi.fn();
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={changed} formatError={wegReviewError} />);
  fireEvent.click(await screen.findByRole('button', { name: action }));
  const dialog = within(screen.getByRole('dialog'));
  if (action === 'Korrektur erfassen') {
    chooseOption(dialog.getByLabelText('Art'), 'OPENING');
    fireEvent.change(dialog.getByLabelText('Korrigierter Anfangsbestand (gesamt) *'), { target: { value: '19.500,00' } });
  } else if (action === 'Korrektur ändern / löschen') {
    fireEvent.change(dialog.getByLabelText('Verbleibender Korrekturbetrag *'), { target: { value: '200,00' } });
  }
  fireEvent.change(dialog.getByLabelText('Begründung *'), { target: { value: 'Bankunterlagen geprüft' } });
  fireEvent.click(dialog.getByRole('button', { name: submit }));
  expect(await dialog.findByRole('alert')).toHaveTextContent('Kein Zugriff. Bitte wenden Sie sich an die Verwaltung.');
  expect(dialog.getByLabelText('Begründung *')).toHaveValue('Bankunterlagen geprüft');
  expect(changed).not.toHaveBeenCalled();
});

it('labels the counter-entry of each component and marks the taken-back original', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { ...correction, id: 'withdrawal', component: 'WITHDRAWAL', amount: '100.00', can_take_back: false },
    { ...correction, id: 'withdrawal-back', component: 'WITHDRAWAL', amount: '-100.00', reverses_entry_id: 'withdrawal', can_take_back: false },
    { ...correction, id: 'adjustment', component: 'ADJUSTMENT', amount: '-50.00', can_take_back: false },
    { ...correction, id: 'adjustment-back', component: 'ADJUSTMENT', amount: '50.00', reverses_entry_id: 'adjustment', can_take_back: false },
    { kind: 'OVERRIDE', id: 'contribution', component: 'CONTRIBUTION', date: '2025-12-31', amount: '300.00', current_amount: '100.00', unit_id: 'unit-1', unit_number: '1', can_take_back: false },
    { kind: 'OVERRIDE', id: 'contribution-back', component: 'CONTRIBUTION', date: '2025-12-31', amount: '-200.00', reverses_entry_id: 'contribution', unit_id: 'unit-1', can_take_back: false },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  expect(await screen.findByText('Rücknahme einer Entnahmekorrektur')).toBeInTheDocument();
  expect(screen.getByText('Rücknahme einer sonstigen Korrektur')).toBeInTheDocument();
  expect(screen.getByText('Verringerung einer Zuführungskorrektur')).toBeInTheDocument();
  expect(screen.getAllByText('Zurückgenommen')).toHaveLength(2);
  expect(screen.queryByRole('button', { name: /Korrektur (zurücknehmen|ändern)/ })).not.toBeInTheDocument();
});

it.each([['500.00', true], ['0.00', false], [undefined, false]])(
  'names the part of the opening that comes from corrections of earlier statements right after the opening: %s', async (opening_corrections, shown) => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, opening_balance: '500.00', closing_balance: '1500.00',
      ...(opening_corrections ? { opening_corrections } : {}) })));
    render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="finalized" onChanged={() => {}} />);
    await screen.findByText('Anfangsbestand');
    const line = screen.queryByText('Anpassung aus Korrekturen früherer Abrechnungen');
    if (!shown) { expect(line).not.toBeInTheDocument(); return; }
    const labels = [...document.querySelectorAll('dl dt')].map(term => term.textContent);
    expect(labels.indexOf('Anpassung aus Korrekturen früherer Abrechnungen')).toBe(labels.indexOf('Anfangsbestand') + 1);
    expect(line!.nextElementSibling).toHaveTextContent('500,00 €');
  });

it('labels a pinned, a counter and a kept row with their reason and says the reason once', async () => {
  const late = { kind: 'LATE_CASH', component: 'CONTRIBUTION', owner_name: 'Änne Groß' };
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { ...late, correction: 'PINNED', movement_id: 'storno-1', date: '2026-12-31', amount: '1000.00',
      reason: 'Rücklagenanteil zurückgenommen (Zahlung vom 20.11.2025)' },
    { ...late, correction: 'COUNTER', movement_id: 'late-1', date: '2026-12-31', amount: '600.00', row_period_end: '2025-12-31',
      reason: 'Gegenbuchung der nachträglichen Rücklagenbuchung der Abrechnung 01.01.2025 bis 31.12.2025' },
    { ...late, correction: 'KEPT', movement_id: 'late-2', date: '2026-12-31', amount: '-300.00',
      reason: 'Rücklagenanteil bereits im Hausgeld-Soll enthalten' },
    { ...late, correction: 'SPLIT_RESERVE', date: '2026-12-31', amount: '-100.00',
      reason: 'Rücklagenanteil bereits im Hausgeld-Soll enthalten' },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="finalized" onChanged={() => {}} />);
  const rows = (await screen.findAllByRole('row')).slice(1);
  expect(rows).toHaveLength(4);
  const cell = (row: HTMLElement) => row.querySelectorAll('td')[1];
  const generic = 'Nachträgliche Buchungen zum abgeschlossenen Jahr · Gebuchte Zuführung';
  for (const [row, reason, amount] of [
    [rows[0], 'Rücklagenanteil zurückgenommen (Zahlung vom 20.11.2025)', '1.000,00 €'],
    [rows[1], 'Gegenbuchung der nachträglichen Rücklagenbuchung der Abrechnung 01.01.2025 bis 31.12.2025', '600,00 €'],
    [rows[2], 'Rücklagenanteil bereits im Hausgeld-Soll enthalten', '-300,00 €'],
  ] as const) {
    expect(cell(row).textContent!.startsWith(reason)).toBe(true);
    expect(cell(row).textContent!.split(reason)).toHaveLength(2);
    expect(cell(row)).not.toHaveTextContent(generic);
    expect(cell(row)).toHaveTextContent('Eigentümer: Änne Groß');
    expect(row.querySelectorAll('td')[2]).toHaveTextContent(amount);
  }
  expect(cell(rows[3])).toHaveTextContent(generic);
  expect(cell(rows[3]).textContent!.split('Rücklagenanteil bereits im Hausgeld-Soll enthalten')).toHaveLength(2);
});

it('names an unknown kind of movement in German and breaks long free text', async () => {
  const long = (letter: string) => letter.repeat(60);
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { kind: 'NEW_KIND', component: 'NEW_COMPONENT', date: '2025-01-15', amount: '1.00', reason: long('r'), owner_name: long('o'),
      payment_id: 'p', payment_note: long('p'), unit_id: 'u', unit_number: long('u'), cost_entry_id: 'c', cost_document_number: long('c') },
  ] })));
  const view = render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  await screen.findByText('15.01.2025');
  const cell = view.container.querySelector('tbody td:nth-child(2)')!;
  expect(cell).toHaveTextContent('Sonstige Buchung · Sonstige Buchung');
  expect(cell).not.toHaveTextContent('NEW_');
  expect(Array.from(cell.querySelectorAll('.breakable-token'), token => token.textContent)).toEqual(['r', 'o', 'p', 'u', 'c'].map(long));
  // A link in a table cell is a flex box: its caption and its name stand in one child, or they fall apart.
  expect(Array.from(cell.querySelectorAll('a'), link => Array.from(link.childNodes, node => node.nodeName))).toEqual([['SPAN'], ['SPAN']]);
});

it.each([['Korrektur ändern / löschen', 'Korrektur löschen', true], ['Korrektur zurücknehmen', 'Zurücknehmen', false]] as const)('puts „Abbrechen“ before the destructive action of %s', async (action, destructive, amount) => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ ...ledger, entries: [
    { id: 'correction-1', kind: 'OVERRIDE', component: amount ? 'CONTRIBUTION' : 'ADJUSTMENT', date: '2025-12-31', amount: '300.00', can_take_back: true,
      ...(amount ? { current_amount: '300.00', unit_id: 'unit-3', unit_number: '3' } : {}), reason: 'Abgeglichen' },
  ] })));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: action }));
  const buttons = within(screen.getByRole('dialog')).getAllByRole('button').filter(button => button.parentElement!.matches('.actions'));
  const names = buttons.map(button => button.textContent);
  expect(names.slice(-2)).toEqual(['Abbrechen', destructive]);
  expect(buttons.at(-1)).toHaveClass('btn--danger');
  expect(buttons.filter(button => button.classList.contains('btn--primary')).map(button => button.textContent)).toEqual(['Abbrechen']);
});

it('says in German that the server could not be reached', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
  render(<ReserveLedgerPanel runId="run-1" propertyId="property-1" status="draft" onChanged={() => {}} />);
  expect(await screen.findByText(/Der Server ist nicht erreichbar\./)).toBeVisible();
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
});
