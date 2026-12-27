import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SourcePartitionPanel } from './SourcePartitionPanel';
import type { LogicalDocument, SourcePartition } from '../../api/intake';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
const whole: LogicalDocument = { id: 'whole', document_ref_id: 'ref', page_start: 1, page_end: 3, verified_page_count: 3, origin: 'inspection', review_state: 'unreviewed', reason: 'Whole' };
const first = { ...whole, id: 'first', page_end: 1 };
const rest = { ...whole, id: 'rest', page_start: 2 };
const revision: SourcePartition = { id: 'revision-1', document_ref_id: 'ref', previous_revision_id: null, revision_number: 1, content_sha256: 'hash',
  verified_page_count: 3, visual_pages_reviewed: true, reason: 'Prior review', created_at: '2026-10-03T12:00:00Z', logical_document_ids: ['whole'] };
function page(onDenied = vi.fn()) { return render(<SourcePartitionPanel refId="ref" documents={[whole, first, rest]} parentBusy={false} parentGeneration={0} onDenied={onDenied} onCreated={vi.fn()} />); }
function respond(url: string) { return url.endsWith('/partition') ? json({ current: null, can_review: true, can_export: true }) : json({ source_kind: 'intake_original', source_id: 'original' }); }
function complete() {
  fireEvent.click(screen.getByLabelText('Seite 1 in Aufteilung aufnehmen'));
  fireEvent.click(screen.getByLabelText('Seiten 2–3 in Aufteilung aufnehmen'));
  fireEvent.change(screen.getByLabelText('Begründung der Aufteilung'), { target: { value: 'Zwei getrennte Rechnungen gesichtet' } });
  fireEvent.click(screen.getByLabelText(/Alle sichtbaren Seiten im Original geprüft/));
}
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it('requires exact coverage and sends an explicit visual review with predecessor', async () => {
  let request: RequestInit | undefined;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') { request = init; return json({ ...revision, logical_document_ids: ['first', 'rest'] }, 201); }
    return respond(url);
  }));
  page(); await screen.findByText('Keine geprüfte Aufteilung vorhanden.');
  expect(screen.getByRole('link', { name: 'Original zur Prüfung öffnen' })).toHaveAttribute('href', '/api/intake-batches/originals/original/content');
  expect(screen.getAllByRole('checkbox').every(box => box.parentElement?.matches('label'))).toBe(true);
  expect(screen.getByRole('button', { name: 'Aufteilung speichern' })).toBeDisabled();
  complete(); fireEvent.click(screen.getByLabelText('Seiten 1–3 in Aufteilung aufnehmen'));
  expect(screen.getByRole('button', { name: 'Aufteilung speichern' })).toBeDisabled();
  fireEvent.click(screen.getByLabelText('Seiten 1–3 in Aufteilung aufnehmen'));
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung speichern' }));
  await waitFor(() => expect(request).toBeDefined());
  expect(JSON.parse(String(request?.body))).toEqual({ logical_document_ids: ['first', 'rest'], reason: 'Zwei getrennte Rechnungen gesichtet', visual_pages_reviewed: true });
  expect(new Headers(request?.headers).get('If-Match')).toBe('"none"');
});

it('retains an uncertain command across refresh and replays the same key and body', async () => {
  const requests: RequestInit[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') { requests.push(init); return json({}, 503); }
    return respond(url);
  }));
  const view = page(); await screen.findByText('Keine geprüfte Aufteilung vorhanden.'); complete();
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung speichern' })); await screen.findByText(/Keine bestätigte Antwort/);
  view.rerender(<SourcePartitionPanel refId="ref" documents={[whole, first, rest]} parentBusy={false} parentGeneration={1} onDenied={vi.fn()} onCreated={vi.fn()} />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Dieselbe Aufteilung erneut senden' })).not.toBeDisabled());
  fireEvent.click(screen.getByRole('button', { name: 'Dieselbe Aufteilung erneut senden' }));
  await waitFor(() => expect(requests).toHaveLength(2));
  expect(requests[0].body).toBe(requests[1].body);
  expect(new Headers(requests[0].headers).get('Idempotency-Key')).toBe(new Headers(requests[1].headers).get('Idempotency-Key'));
});

it('preserves edits on conflict until the user adopts the newest revision', async () => {
  let advanced = false;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') { advanced = true; return json({}, 409); }
    return advanced && url.endsWith('/partition') ? json({ current: revision, can_review: true, can_export: true }) : respond(url);
  }));
  page(); await screen.findByText('Keine geprüfte Aufteilung vorhanden.'); complete();
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung speichern' })); await screen.findByText('Geprüfte Aufteilung · Version 1');
  expect(screen.getByLabelText('Begründung der Aufteilung')).toHaveValue('Zwei getrennte Rechnungen gesichtet');
  expect(screen.getByRole('button', { name: 'Aufteilung speichern' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Neueste Aufteilung übernehmen' }).parentElement).toHaveClass('actions');
  fireEvent.click(screen.getByRole('button', { name: 'Neueste Aufteilung übernehmen' }));
  expect(screen.getByLabelText('Seiten 1–3 in Aufteilung aufnehmen')).toBeChecked();
  expect(screen.getByLabelText('Begründung der Aufteilung')).toHaveValue('');
});

it('clears review evidence on denial and stops acting after unmount', async () => {
  let finish: ((value: Response) => void) | undefined;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => init?.method === 'POST' ? await new Promise<Response>(resolve => { finish = resolve; }) : respond(url)));
  const denied = vi.fn(); const view = page(denied); await screen.findByText('Keine geprüfte Aufteilung vorhanden.'); complete();
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung speichern' })); await waitFor(() => expect(finish).toBeDefined());
  view.unmount(); finish!(json({}, 404)); await Promise.resolve(); await Promise.resolve(); expect(denied).not.toHaveBeenCalled();
});

it('creates a bounded page candidate and preserves the exact uncertain range request', async () => {
  const requests: RequestInit[] = []; const created = vi.fn(); const denied = vi.fn();
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/logical-documents' && init?.method === 'POST') { requests.push(init); return requests.length === 1 ? json({}, 503) : json({ ...whole, page_end: 2 }, 201); }
    return respond(url);
  }));
  const view = render(<SourcePartitionPanel refId="ref" documents={[whole, first, rest]} parentBusy={false} parentGeneration={0} onDenied={denied} onCreated={created} />);
  await screen.findByText('Keine geprüfte Aufteilung vorhanden.');
  fireEvent.change(screen.getByLabelText('Erste Seite'), { target: { value: '1' } });
  fireEvent.change(screen.getByLabelText('Letzte Seite'), { target: { value: '4' } });
  fireEvent.change(screen.getByLabelText('Grund für den Seitenbereich'), { target: { value: 'Invoice plus annex' } });
  expect(screen.getByRole('button', { name: 'Seitenbereich anlegen', hidden: true })).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Letzte Seite'), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Seitenbereich anlegen', hidden: true }));
  await screen.findByText(/Wiederholen Sie denselben Seitenbereich/);
  view.rerender(<SourcePartitionPanel refId="ref" documents={[whole, first, rest]} parentBusy={false} parentGeneration={1} onDenied={denied} onCreated={created} />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Denselben Seitenbereich erneut senden', hidden: true })).not.toBeDisabled());
  fireEvent.click(screen.getByRole('button', { name: 'Denselben Seitenbereich erneut senden', hidden: true }));
  await waitFor(() => expect(created).toHaveBeenCalledOnce());
  expect(requests[0].body).toBe(requests[1].body);
  expect(new Headers(requests[0].headers).get('Idempotency-Key')).toBe(new Headers(requests[1].headers).get('Idempotency-Key'));
});

it('hides source evidence and editing after a failed fresh partition read', async () => {
  let offline = false;
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/partition') ? (offline ? json({}, 503) : json({ current: revision, can_review: true, can_export: true })) : respond(url)));
  page(); await screen.findByText('Prior review'); offline = true;
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung aktualisieren' }));
  await screen.findByText(/Aufteilung ist derzeit nicht verfügbar/);
  expect(screen.queryByText('Prior review')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Aufteilung speichern' })).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Original zur Prüfung öffnen' })).not.toBeInTheDocument();
});

it('notifies the parent and clears data after review permission is revoked', async () => {
  const denied = vi.fn();
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => init?.method === 'POST' ? json({}, 404) : respond(url)));
  page(denied); await screen.findByText('Keine geprüfte Aufteilung vorhanden.'); complete();
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung speichern' }));
  await waitFor(() => expect(denied).toHaveBeenCalledOnce());
  expect(screen.queryByRole('button', { name: 'Aufteilung speichern' })).not.toBeInTheDocument();
});


it('retains an uncertain range across a failed partition read and recovery', async () => {
  const requests: RequestInit[] = []; let offline = false;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') { requests.push(init); return json({}, 503); }
    return offline && url.endsWith('/partition') ? json({}, 503) : respond(url);
  }));
  page(); await screen.findByText('Keine geprüfte Aufteilung vorhanden.');
  fireEvent.change(screen.getByLabelText('Erste Seite'), { target: { value: '1' } });
  fireEvent.change(screen.getByLabelText('Letzte Seite'), { target: { value: '2' } });
  fireEvent.change(screen.getByLabelText('Grund für den Seitenbereich'), { target: { value: 'Boundary reviewed' } });
  fireEvent.click(screen.getByRole('button', { name: 'Seitenbereich anlegen', hidden: true }));
  await screen.findByText(/Wiederholen Sie denselben Seitenbereich/); offline = true;
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung aktualisieren' }));
  await screen.findByText(/Aufteilung ist derzeit nicht verfügbar/); offline = false;
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung aktualisieren' }));
  await screen.findByText('Keine geprüfte Aufteilung vorhanden.');
  fireEvent.click(screen.getByRole('button', { name: 'Denselben Seitenbereich erneut senden', hidden: true }));
  await waitFor(() => expect(requests).toHaveLength(2));
  expect(requests[0].body).toBe(requests[1].body);
  expect(new Headers(requests[0].headers).get('Idempotency-Key')).toBe(new Headers(requests[1].headers).get('Idempotency-Key'));
});

it('does not offer original opening without export permission', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/partition') ? json({ current: null, can_review: true, can_export: false }) : respond(url)));
  page(); await screen.findByText('Für das Öffnen des Originals fehlt die Exportberechtigung.');
  expect(screen.queryByRole('link', { name: 'Original zur Prüfung öffnen' })).not.toBeInTheDocument();
  expect(screen.getByLabelText('Begründung der Aufteilung')).not.toBeDisabled();
});

it('identifies uncovered and overlapping original pages, and cancelling restores the saved split', async () => {
  const full = { ...whole, page_end: 4, verified_page_count: 4 };
  const insurance = { ...full, id: 'insurance', page_end: 2 };
  const water = { ...full, id: 'water', page_start: 3 };
  const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async url => url.endsWith('/partition')
    ? json({ current: { ...revision, verified_page_count: 4 }, can_review: true, can_export: true }) : respond(url));
  vi.stubGlobal('fetch', fetch);
  render(<SourcePartitionPanel refId="ref" documents={[full, insurance, water]} parentBusy={false} parentGeneration={0} onDenied={vi.fn()} onCreated={vi.fn()} />);
  await screen.findByText('Geprüfte Aufteilung · Version 1');
  fireEvent.click(screen.getByLabelText('Seiten 1–2 in Aufteilung aufnehmen'));
  expect(screen.getByText('Seiten 1–2: mehrfach enthalten')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Aufteilung speichern' })).toBeDisabled();
  fireEvent.click(screen.getByLabelText('Seiten 1–4 in Aufteilung aufnehmen'));
  expect(screen.getByText('Seiten 3–4: fehlen')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Aufteilung speichern' })).toBeDisabled();
  fireEvent.click(screen.getByLabelText('Seiten 3–4 in Aufteilung aufnehmen'));
  fireEvent.change(screen.getByLabelText('Begründung der Aufteilung'), { target: { value: 'Two invoices' } });
  fireEvent.click(screen.getByLabelText(/Alle sichtbaren Seiten im Original geprüft/));
  expect(screen.getByRole('button', { name: 'Aufteilung speichern' })).toBeEnabled();
  expect(screen.getByText(/Ein Original mit mehreren Seiten wird erst/)).toBeVisible();
  expect(screen.getByText('Nach dem Speichern können die ausgewählten Belege ausgewertet werden.')).toBeVisible();
  expect(screen.getByText('Beleg 2 umfasst die Seiten 1–2.')).toBeVisible();
  expect(screen.getByText('Beleg 3 umfasst die Seiten 3–4.')).toBeVisible();
  expect(screen.getByText('Beleg 1 (Seiten 1–4) wird nicht ausgewertet.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilung abbrechen' }));
  expect(screen.getByLabelText('Seiten 1–4 in Aufteilung aufnehmen')).toBeChecked();
  expect(screen.getByLabelText('Seiten 1–2 in Aufteilung aufnehmen')).not.toBeChecked();
  expect(screen.getByLabelText('Seiten 3–4 in Aufteilung aufnehmen')).not.toBeChecked();
  expect(screen.getByLabelText('Begründung der Aufteilung')).toHaveValue('');
  expect(screen.getByText('Prior review')).toBeVisible();
  expect(fetch.mock.calls.every(([, init]) => init?.method !== 'POST')).toBe(true);
});

it('allows a reader to inspect the numbered source without offering an edit or cancel action', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/partition')
    ? json({ current: revision, can_review: false, can_export: true }) : respond(url)));
  page();
  await screen.findByText('Geprüfte Aufteilung · Version 1');
  const inspect = screen.getByRole('button', { name: 'Originalseiten ansehen' });
  fireEvent.click(inspect);
  expect(screen.getByRole('heading', { name: 'Originalseiten' })).toHaveFocus();
  expect(inspect).not.toHaveAttribute('aria-pressed');
  expect(screen.getByRole('region', { name: 'Originalseiten' })).toHaveTextContent('Seiten 1–3');
  fireEvent.click(screen.getByRole('button', { name: 'Zurück zur Aufteilung' }));
  expect(inspect).toHaveFocus();
  expect(screen.queryByRole('button', { name: 'Aufteilung abbrechen' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Aufteilung speichern' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Privaten Auszug erzeugen' })).not.toBeInTheDocument();
  expect(screen.getByLabelText('Beleg für den Auszug')).toBeEnabled();
});


it('groups missing and overlapping ranges in a 200-page original and requires exact coverage', async () => {
  const full = { ...whole, page_end: 200, verified_page_count: 200 };
  const half = { ...full, id: 'half', page_end: 100 };
  const remainder = { ...full, id: 'remainder', page_start: 101 };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => respond(url)));
  render(<SourcePartitionPanel refId="ref" documents={[full, half, remainder]} parentBusy={false} parentGeneration={0} onDenied={vi.fn()} onCreated={vi.fn()} />);
  await screen.findByText('Keine geprüfte Aufteilung vorhanden.');
  expect(screen.getByText('Seiten 1–200: fehlen')).toBeVisible();
  fireEvent.click(screen.getByLabelText('Seiten 1–200 in Aufteilung aufnehmen'));
  fireEvent.click(screen.getByLabelText('Seiten 1–100 in Aufteilung aufnehmen'));
  expect(screen.getByText('Seiten 1–100: mehrfach enthalten')).toBeVisible();
  fireEvent.click(screen.getByLabelText('Seiten 1–200 in Aufteilung aufnehmen'));
  expect(screen.getByText('Seiten 101–200: fehlen')).toBeVisible();
  fireEvent.click(screen.getByLabelText('Seiten 101–200 in Aufteilung aufnehmen'));
  expect(screen.queryByRole('list', { name: 'Seiten mit fehlender oder mehrfacher Zuordnung' })).not.toBeInTheDocument();
  expect(screen.getByText('Jede sichtbare Seite ist genau einmal enthalten.')).toBeVisible();
  expect(screen.getByText('Seite 200 · Beleg 1')).toBeVisible();
});

function restoreDraft(documents: LogicalDocument[], selected = documents.map(item => item.id)) {
  vi.stubGlobal('fetch', async (url: string) => respond(url));
  const initialDraft = { expected: null, selected, reason: 'Reviewed', pendingKey: 'pending', acknowledged: true };
  const onDraftChange = vi.fn();
  render(<SourcePartitionPanel refId="ref" documents={documents} initialDraft={initialDraft} onDraftChange={onDraftChange}
    parentBusy={false} parentGeneration={0} onDenied={vi.fn()} onCreated={vi.fn()} />);
  return onDraftChange;
}

it.each([
  ['XML', { ...whole, page_start: null, page_end: null, verified_page_count: null }, 'Beleg 1 umfasst das gesamte XML-Dokument.'],
  ['single-page', { ...whole, page_end: 1, verified_page_count: 1 }, 'Beleg 1 umfasst die Seite 1.'],
] as const)('does not tie extraction to saving a split for an original of type %s', async (_, document, description) => {
  restoreDraft([document]);
  expect(await screen.findByText(description)).toBeVisible();
  expect(screen.queryAllByText(/Nach dem Speichern|eigenen Seiten|Ein Original mit mehreren Seiten/)).toHaveLength(0);
});

it('requires fresh acknowledgement even when stored history contains a checked acknowledgement', async () => {
  restoreDraft([whole]);
  expect(await screen.findByLabelText(/Alle sichtbaren Seiten im Original geprüft/)).not.toBeChecked();
  expect(screen.getByRole('button', { name: 'Aufteilung speichern' })).toBeDisabled();
});

it.each(['selection', 'reason'])('drops the pending command key when the restored %s changes', async field => {
  const changed = restoreDraft([whole]);
  const reason = await screen.findByLabelText('Begründung der Aufteilung');
  if (field === 'selection') fireEvent.click(screen.getByLabelText('Seiten 1–3 in Aufteilung aufnehmen'));
  else fireEvent.change(reason, { target: { value: 'Revised' } });
  expect(changed).toHaveBeenLastCalledWith(expect.objectContaining({ pendingKey: undefined }));
});

it.each([
  { pages: 3, ranges: [[1, 2]], messages: ['Seite 3: fehlt'] },
  { pages: 5, ranges: [[1, 2], [4, 4]], messages: ['Seite 3: fehlt', 'Seite 5: fehlt'] },
  { pages: 3, ranges: [[1, 2], [2, 2]], messages: ['Seite 2: mehrfach enthalten', 'Seite 3: fehlt'] },
])('reports distinct coverage problems for $ranges', async ({ pages, ranges, messages }) => {
  restoreDraft(ranges.map(([start, end], index) => ({
    ...whole, id: String(index), verified_page_count: pages, page_start: start, page_end: end,
  })));
  const problems = await screen.findByRole('list', { name: 'Seiten mit fehlender oder mehrfacher Zuordnung' });
  expect(Array.from(problems.children, item => item.textContent)).toEqual(messages);
});
