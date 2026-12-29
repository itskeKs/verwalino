import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { chooseOption, nativeSelect } from "../test/select";
import { AuthCtx } from "../auth/useAuth";
import { api, ApiError } from "../api/client";
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { PaymentDetailPage } from './PaymentDetailPage';

const adminAuth = { loading: false, session: { user_id: "admin", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() };

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const json = (value: unknown) => new Response(JSON.stringify(value), { status: 200, headers: { 'Content-Type': 'application/json' } });

it('shows the booked payout receipt and resolution wording with read-only links', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url === '/api/payments/payout' ? {
    id: 'payout', property_id: 'property', bank_account_id: 'bank', payment_type: 'RUECKLAGENENTNAHME',
    amount: '1200.00', direction: 'OUT', value_date: '2025-02-01', status: 'booked',
    reserve_cost_entry_id: 'cost', reserve_register_entry_id: 'resolution',
  } : url === '/api/cost-entries/cost' ? { id: 'cost', document_number: 'RE-Ä-123' }
    : url === '/api/meetings/register/property' ? [{ id: 'resolution', sequence_number: 42, wording: 'Dachreparatur aus der Erhaltungsrücklage finanzieren' }] : [])));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/payout']}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  expect(await screen.findByRole('link', { name: 'RE-Ä-123' })).toHaveAttribute('href', '/kosten/cost');
  expect(screen.getByRole('link', { name: 'Beschluss Nr. 42 · Dachreparatur aus der Erhaltungsrücklage finanzieren' }))
    .toHaveAttribute('href', '/beschluss-sammlung?property_id=property#beschluss-resolution');
  expect(screen.queryByLabelText('Bestätigter Kostenbeleg *')).not.toBeInTheDocument();
});

it('links both references on an imported payout draft before booking', async () => {
  let payment = { id: 'payout', bank_transaction_id: 'transaction', property_id: 'property', bank_account_id: 'bank', payment_type: 'RUECKLAGENENTNAHME',
    amount: '1200.00', direction: 'OUT', value_date: '2026-01-03', status: 'draft',
    reserve_cost_entry_id: null as string | null, reserve_register_entry_id: null as string | null };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'PATCH') { payment = { ...payment, ...JSON.parse(init.body as string) }; return json(payment); }
    if (url.endsWith('/book')) { payment = { ...payment, status: 'booked' }; return json(payment); }
    if (url === '/api/payments/payout') return json(payment);
    if (url.startsWith('/api/cost-entries')) return json([{ id: 'cost', document_number: 'RE-Ä-123', gross_amount: '1200.00', status: 'confirmed', superseded_by_id: null }]);
    if (url.startsWith('/api/meetings/register/')) return json([{ id: 'resolution', sequence_number: 42, wording: 'Dachreparatur', result: 'ANGENOMMEN' }]);
    return json([]);
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/payout']}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  const missing = await screen.findByRole('alert');
  expect(missing).toHaveTextContent('bleibt ein Entwurf');
  // The notice stands above the action row, not inside it.
  expect(missing.closest('.actions')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Entwurf verwerfen' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Bearbeiten' }));
  const cost = await screen.findByLabelText('Bestätigter Kostenbeleg *');
  await waitFor(() => expect(cost).not.toBeDisabled());
  chooseOption(cost, 'cost');
  chooseOption(screen.getByLabelText('Beschluss-Sammlung *'), 'resolution');
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await screen.findByRole('button', { name: 'Buchen' });
  expect(payment.reserve_cost_entry_id).toBe('cost');
  expect(payment.reserve_register_entry_id).toBe('resolution');
  fireEvent.click(screen.getByRole('button', { name: 'Buchen' }));
  await confirmInApp("Buchen");
  await waitFor(() => expect(payment.status).toBe('booked'));
});

it('confirms release of an imported payout and returns to its bank transactions', async () => {
  const payment = { id: 'payout', bank_transaction_id: 'transaction', bank_account_id: 'bank', property_id: 'property',
    payment_type: 'RUECKLAGENENTNAHME', amount: '1200.00', direction: 'OUT', value_date: '2025-02-03', status: 'draft',
    reserve_cost_entry_id: null, reserve_register_entry_id: null };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => init?.method === 'DELETE'
    ? new Response(null, { status: 204 }) : json(url === '/api/payments/payout' ? payment : []));
  vi.stubGlobal('fetch', fetchMock);
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/payout']}><Routes>
    <Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} />
    <Route path="/bankkonten/bank/umsaetze" element={<p>Bankumsätze · Neu</p>} />
  </Routes></MemoryRouter></AuthCtx.Provider>);
  const release = await screen.findByRole('button', { name: 'Zuordnung lösen' });
  fireEvent.click(release);
  expect(screen.getByRole('dialog')).toHaveTextContent('Neu');
  await confirmInApp('Abbrechen');
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false);
  fireEvent.click(release);
  await confirmInApp("Zuordnung lösen");
  await screen.findByText('Bankumsätze · Neu');
  expect(fetchMock).toHaveBeenCalledWith('/api/payments/payout', expect.objectContaining({ method: 'DELETE' }));
});

it('retains the imported draft and displays the bound refusal after a release attempt', async () => {
  const payment = { id: 'payout', bank_transaction_id: 'transaction', bank_account_id: 'bank', property_id: 'property',
    payment_type: 'RUECKLAGENENTNAHME', amount: '1200.00', direction: 'OUT', value_date: '2025-02-03', status: 'draft' };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => init?.method === 'DELETE'
    ? new Response(JSON.stringify({ detail: { code: 'RESERVE_IMPORTED_DRAFT_BOUND', message: 'Diese Zuordnung bleibt gebunden.' } }), { status: 409 })
    : json(url === '/api/payments/payout' ? payment : [])));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/payout']}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(await screen.findByRole('button', { name: 'Zuordnung lösen' }));
  await confirmInApp("Zuordnung lösen");
  await screen.findByText('Diese Zuordnung bleibt gebunden.');
  expect(screen.getByRole('button', { name: 'Zuordnung lösen' })).toBeEnabled();
});

it.each(['booked', 'evidenced'])('offers no release for a %s imported payout', async state => {
  const payment = { id: 'payout', bank_transaction_id: 'transaction', bank_account_id: 'bank', property_id: 'property',
    payment_type: 'RUECKLAGENENTNAHME', amount: '1200.00', direction: 'OUT', value_date: '2025-02-03',
    status: state === 'booked' ? 'booked' : 'draft', reserve_cost_entry_id: 'cost', reserve_register_entry_id: 'register' };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url === '/api/payments/payout' ? payment : [])));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/payout']}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  await screen.findByRole('heading', { name: /Zahlung/ });
  expect(screen.queryByRole('button', { name: 'Zuordnung lösen' })).not.toBeInTheDocument();
});

it.each([
  [new ApiError(404, "Zahlung nicht gefunden."), "Zahlung nicht gefunden."],
  [new ApiError(401, "Unauthorized"), "Nicht authentifiziert."],
  [new Error("Synthetic network failure"), "Synthetic network failure"],
])("renders load errors without the API class prefix and preserves auth and fallback: %s", async (error, expected) => {
  const get = vi.spyOn(api, "get").mockRejectedValue(error);
  try {
    render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={["/zahlungen/missing"]}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
    const rendered = await screen.findByText(expected, { exact: true });
    expect(rendered.firstChild?.textContent?.trim()).toBe(expected);
    expect(screen.getByRole("button", { name: "Erneut laden" })).toBeEnabled();
    expect(screen.queryByText(/ApiError:/)).not.toBeInTheDocument();
  } finally { get.mockRestore(); }
});

it('shows the unit an owner payment names next to the owner', async () => {
  const payment = { id: 'bernd', property_id: 'property', bank_account_id: 'bank', payment_type: 'HAUSGELD_VORSCHUSS',
    amount: '40.00', direction: 'IN', value_date: '2026-03-02', status: 'booked', owner_profile_id: 'owner', unit_id: 'unit-2' };
  const rows: Record<string, unknown> = {
    '/api/payments/bernd': payment, '/api/owner-profiles': [{ id: 'owner', person_id: 'person' }],
    '/api/persons': [{ id: 'person', first_name: 'Bernd', last_name: 'Brandt' }],
    '/api/units': [{ id: 'unit-1', property_id: 'property', number: '1' }, { id: 'unit-2', property_id: 'property', number: '2' }],
  };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(rows[url] ?? [])));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/bernd']}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  const counterparty = (await screen.findByRole('rowheader', { name: 'Gegenpartei' })).nextElementSibling!;
  expect(counterparty).toHaveTextContent('Eigentümer: Bernd Brandt');
  expect(counterparty).toHaveTextContent('Einheit: 2');
});

it.each([
  ['storniert', { id: 'original', reversed_by_id: 'storno', status: 'booked' }, 'Diese Zahlung wurde storniert.', 'Stornobuchung anzeigen', '/zahlungen/storno'],
  ['ein Storno', { id: 'storno', reverses_id: 'original', is_storno: true, status: 'booked' }, 'Dies ist eine Stornobuchung (Gegenbuchung).', 'Originalbuchung anzeigen', '/zahlungen/original'],
])('says in a sentence that a payment is %s and puts the link beside it', async (_name, extra, sentence, linkText, href) => {
  const payment = { property_id: 'property', bank_account_id: 'bank', payment_type: 'KALTMIETE', amount: '40.00', direction: 'IN', value_date: '2026-03-02', ...extra };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url === `/api/payments/${payment.id}` ? payment : [])));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={[`/zahlungen/${payment.id}`]}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  const link = await screen.findByRole('link', { name: linkText });
  expect(link).toHaveAttribute('href', href);
  expect(link.parentElement).toHaveTextContent(`${sentence} ${linkText}`);
  expect(link.parentElement?.textContent).not.toMatch(/ zu\s*$| durch\s*$/);
});

it('shows no unit for a payment that names none', async () => {
  const payment = { id: 'plain', property_id: 'property', bank_account_id: 'bank', payment_type: 'HAUSGELD_VORSCHUSS',
    amount: '40.00', direction: 'IN', value_date: '2026-03-02', status: 'booked', owner_profile_id: 'owner', unit_id: null };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url === '/api/payments/plain' ? payment : [])));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/plain']}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText('Gegenpartei');
  expect(screen.queryByText(/Einheit/)).not.toBeInTheDocument();
});

it('shows the returned account warning after booking a directly opened draft', async () => {
  const draft = { id: 'deposit', property_id: 'property', bank_account_id: 'bank', payment_type: 'KAUTION',
    amount: '1500.00', direction: 'IN', value_date: '2026-03-02', status: 'draft' };
  const path = '/api/payments/deposit';
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url === path ? draft : url === path + '/book' ? {
    ...draft, status: 'booked', account_type_warning: 'DEPOSIT_ACCOUNT_TYPE_MISMATCH',
  } : [])));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/deposit']}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  expect(screen.queryByText('Kautionszahlungen gehören auf ein Kautionskonto.')).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button', { name: 'Buchen' }));
  await confirmInApp("Buchen");
  expect(await screen.findByRole('heading', { name: 'Zahlung Gebucht' })).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('Kautionszahlungen gehören auf ein Kautionskonto.');
});

it('edits the period month of a draft by name before the year and patches its number', async () => {
  let payment = { id: 'draft', property_id: 'property', bank_account_id: 'bank', payment_type: 'KALTMIETE', amount: '700.00', direction: 'IN',
    value_date: '2026-03-01', status: 'draft', period_year: 2026 as number | null, period_month: null as number | null };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'PATCH') { payment = { ...payment, ...JSON.parse(init.body as string) }; return json(payment); }
    return json(url === '/api/payments/draft' ? payment : []);
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/draft']}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(await screen.findByRole('button', { name: 'Bearbeiten' }));
  const month = screen.getByRole('combobox', { name: 'Monat' });
  expect(month.compareDocumentPosition(screen.getByLabelText('Jahr'))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  for (const [name, value] of [['min', '2000'], ['max', '2100'], ['step', '1']]) expect(screen.getByLabelText('Jahr')).toHaveAttribute(name, value);
  expect(nativeSelect(month)).toHaveValue('');
  expect(within(nativeSelect(month)).getAllByRole('option', { hidden: true }).map(option => option.textContent).slice(0, 2)).toEqual(['Ohne Monat', 'Januar']);
  chooseOption(month, '3');
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await waitFor(() => expect(payment.period_month).toBe(3));
});

const showPayment = (id: string) => render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={[`/zahlungen/${id}`]}><Routes><Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter></AuthCtx.Provider>);

it('keeps the way back and the title when the payment cannot be loaded', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
  showPayment('gone');
  expect(await screen.findByRole('alert')).toHaveTextContent('Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.');
  expect(screen.getByRole('heading', { level: 1, name: 'Zahlung' })).toBeVisible();
  expect(screen.getByRole('link', { name: '← Alle Zahlungen' })).toHaveAttribute('href', '/zahlungen');
  expect(screen.getByRole('button', { name: 'Erneut laden' })).toBeEnabled();
});

it('names an unreachable server in German when booking fails', async () => {
  const draft = { id: 'draft', property_id: 'property', bank_account_id: 'bank', payment_type: 'KALTMIETE', amount: '700.00', direction: 'IN', value_date: '2026-03-01', status: 'draft' };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.endsWith('/book')) throw new TypeError('Failed to fetch');
    return json(url === '/api/payments/draft' ? draft : []);
  }));
  showPayment('draft');
  fireEvent.click(await screen.findByRole('button', { name: 'Buchen' }));
  await confirmInApp('Buchen');
  expect(await screen.findByRole('alert')).toHaveTextContent('Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.');
});

it('returns to the payment list after „Entwurf verwerfen“ and hands it the confirmation', async () => {
  const payment = { id: 'draft', bank_account_id: 'bank', property_id: 'property', payment_type: 'KALTMIETE', amount: '700.00',
    direction: 'IN', value_date: '2026-03-02', status: 'draft' };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => init?.method === 'DELETE'
    ? new Response(null, { status: 204 }) : json(url === '/api/payments/draft' ? payment : [])));
  function List() { return <p>Liste: {(useLocation().state as { notice?: string } | null)?.notice}</p>; }
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={['/zahlungen/draft']}><Routes>
    <Route path="/zahlungen/:paymentId" element={<ConfirmProvider><PaymentDetailPage /></ConfirmProvider>} />
    <Route path="/zahlungen" element={<List />} />
  </Routes></MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(await screen.findByRole('button', { name: 'Entwurf verwerfen' }));
  await confirmInApp('Entwurf verwerfen');
  expect(await screen.findByText('Liste: Der Zahlungsentwurf wurde verworfen und aus den Entwürfen entfernt.')).toBeInTheDocument();
});
