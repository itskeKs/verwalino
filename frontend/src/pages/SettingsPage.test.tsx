import { chooseOption, nativeSelect } from "../test/select";
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { SettingsPage } from './SettingsPage';
import { api } from '../api/client';

const auth = vi.hoisted(() => ({ session: { user_id:'admin', organization_id:'org-a', role:'OWNER_ADMIN' } }));
vi.mock('../auth/useAuth', () => ({ useAuth: () => auth }));
const initial = { provider:'openai', base_url:null, key_set:false, model:null, import_enabled:false, qa_enabled:false, monthly_limit_usd:null, price_known:false, invoice_processing_enabled:true, inbox_processing_enabled:true };
const byUrl = (value: object) => vi.spyOn(api, 'get').mockImplementation(async (url: string) => (url.includes('/legal-assents') ? [] : value) as never);
function renderSettings() { return render(<MemoryRouter><SettingsPage /></MemoryRouter>); }
beforeEach(() => {
  vi.restoreAllMocks(); auth.session.role = 'OWNER_ADMIN'; auth.session.user_id = 'admin';
  byUrl(initial);
});

it('links the owner-administrator directly to the organization data card', () => {
  renderSettings();
  expect(screen.getByRole('link', { name: 'Organisationsdaten exportieren' })).toHaveAttribute('href', '/users#organization-data-title');
});

it('allows every listed model, explains unknown prices and clears a saved key', async () => {
  vi.spyOn(api,'post').mockResolvedValue({models:[{id:'future-model-with-a-long-name-2026-11-07', evaluated:false, price_known:false},{id:'evaluated-model', evaluated:true, price_known:true}]});
  const save = vi.spyOn(api,'put').mockImplementation(async (_url, body) => ({...initial, ...body as object, key_set:true}));
  renderSettings();
  const key = await screen.findByLabelText('API-Schlüssel');
  fireEvent.change(key,{target:{value:'synthetic-entered-key'}});
  fireEvent.click(screen.getByRole('button',{name:'Modelle laden'}));
  await within(nativeSelect(screen.getByLabelText('Informationen extrahieren'))).findByRole('option',{ hidden: true,name:'evaluated-model · geprüft'});
  // Both model roles list the same provider models.
  expect(within(nativeSelect(screen.getByLabelText('Dokumente einlesen'))).getByRole('option',{ hidden: true,name:'evaluated-model · geprüft'})).toBeInTheDocument();
  chooseOption(screen.getByLabelText('Informationen extrahieren'), 'future-model-with-a-long-name-2026-11-07');
  expect(screen.getByText(/Für das Modell „Informationen extrahieren“ ist kein Preis bekannt/)).toBeVisible();
  fireEvent.click(screen.getByLabelText('Teilungserklärungen importieren sowie Rechnungen und Dokumente im Posteingang auswerten'));
  fireEvent.click(screen.getByLabelText('Fragen zum Objektwissen'));
  fireEvent.change(screen.getByLabelText('Monatliches Limit in USD (optional)'),{target:{value:'12.50'}});
  fireEvent.click(screen.getByRole('button',{name:'KI-Einstellungen speichern'}));
  await screen.findByText('KI-Einstellungen gespeichert. Sie gelten ab dem nächsten Auftrag oder der nächsten Frage.');
  expect(key).toHaveValue('');
  expect(save).toHaveBeenCalledWith('/api/organizations/org-a/ai-settings',expect.objectContaining({api_key:'synthetic-entered-key', import_enabled:true,qa_enabled:true,monthly_limit_usd:'12.50'}));
});

it('retains a typed key and chosen model after a failed save', async () => {
  byUrl({...initial, key_set:true,model:'gpt-5.6-luna',price_known:true});
  vi.spyOn(api,'put').mockRejectedValue(new Error('Speichern fehlgeschlagen.'));
  renderSettings();
  const key = await screen.findByLabelText('API-Schlüssel');
  fireEvent.change(key,{target:{value:'synthetic-replacement'}});
  fireEvent.click(screen.getByRole('button',{name:'KI-Einstellungen speichern'}));
  await screen.findByRole('alert');
  expect(key).toHaveValue('synthetic-replacement');
  expect(nativeSelect(screen.getByLabelText('Informationen extrahieren'))).toHaveValue('gpt-5.6-luna');
});

it.each(['CLERK', 'READ_ONLY'])('keeps personal settings and hides organization actions from %s', async role => {
  auth.session.role = role;
  renderSettings();
  expect(screen.getByRole('heading',{name:'Zweiter Faktor'})).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Organisationsdaten exportieren' })).not.toBeInTheDocument();
  expect(screen.queryByLabelText('API-Schlüssel')).not.toBeInTheDocument();
  await waitFor(() => expect(api.get).not.toHaveBeenCalledWith(expect.stringContaining('/ai-settings')));
});


it('switches provider and endpoint without carrying the old key or model to discovery', async () => {
  byUrl({...initial, key_set:true, model:'gpt-5.6-luna'});
  const discover = vi.spyOn(api,'post').mockResolvedValue({models:[{id:'local-very-long-model-name',evaluated:false,price_known:false}]});
  renderSettings();
  chooseOption(await screen.findByLabelText('Anbieter'), 'openai_compatible');
  expect(nativeSelect(screen.getByLabelText('Informationen extrahieren'))).toHaveValue('');
  expect(screen.getByRole('button',{name:'Modelle laden'})).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Adresse des Anbieters'), {target:{value:'http://localhost:11434/v1'}});
  fireEvent.change(screen.getByLabelText('API-Schlüssel'), {target:{value:'synthetic-local-placeholder'}});
  fireEvent.click(screen.getByRole('button',{name:'Modelle laden'}));
  await within(nativeSelect(screen.getByLabelText('Dokumente einlesen'))).findByRole('option',{ hidden: true,name:'local-very-long-model-name'});
  expect(discover).toHaveBeenCalledWith('/api/organizations/org-a/ai-settings/models', {provider:'openai_compatible',base_url:'http://localhost:11434/v1',api_key:'synthetic-local-placeholder'});
});


it('saves an endpoint timeout and resets it when the destination changes', async () => {
  byUrl({...initial,provider:'openai_compatible',base_url:'http://localhost:11434/v1',request_timeout_seconds:240});
  const save = vi.spyOn(api,'put').mockImplementation(async (_url,body) => ({...initial,...body as object}));
  renderSettings();
  const timeout = await screen.findByLabelText('Zeitlimit pro Anfrage in Sekunden (optional)');
  expect(timeout).toHaveValue(240);
  fireEvent.change(timeout,{target:{value:'300'}});
  fireEvent.click(screen.getByRole('button',{name:'KI-Einstellungen speichern'}));
  await screen.findByText('KI-Einstellungen gespeichert. Sie gelten ab dem nächsten Auftrag oder der nächsten Frage.');
  expect(save).toHaveBeenCalledWith('/api/organizations/org-a/ai-settings',expect.objectContaining({request_timeout_seconds:300}));
  fireEvent.change(screen.getByLabelText('Adresse des Anbieters'),{target:{value:'http://localhost:1234/v1'}});
  expect(timeout).toHaveValue(null);
  expect(timeout).toHaveAttribute('placeholder','180');
});

it('words the recovery hint in German and gives the second-factor card the gap of its neighbours', async () => {
  vi.spyOn(api, 'get').mockImplementation(async (url: string) => (url.includes('/legal-assents') ? [] : url === '/api/auth/second-factor' ? { enrolled: true } : initial) as never);
  renderSettings();
  const card = (await screen.findByRole('heading', { name: 'Zweiter Faktor' })).closest('section')!;
  expect(card).toHaveTextContent('Ohne Telefon melden Sie sich mit einem der zehn Wiederherstellungscodes an.');
  expect(card).not.toHaveTextContent('signieren');
  // The page owns the 24 px between its cards: the cards share one grid and carry no margin of their own.
  const neighbour = screen.getByRole('heading', { name: 'KI für Ihre Organisation' }).closest('section')!;
  expect(card.parentElement).toHaveClass('grid', 'gap-6');
  expect(neighbour.parentElement).toBe(card.parentElement);
  for (const name of ['mt-6', 'p-5', 'mt-4']) expect(card).not.toHaveClass(name);
});

it('starts every card afresh when another account takes over the page', async () => {
  const page = () => <MemoryRouter><SettingsPage /></MemoryRouter>;
  const reads = (path: string) => vi.mocked(api.get).mock.calls.filter(([url]) => url === path).length;
  const { rerender } = render(page());
  fireEvent.change(await screen.findByLabelText('API-Schlüssel'), { target: { value: 'synthetic-typed-key' } });
  // Another account of the same organization: nothing but the page's own key tells the cards apart.
  auth.session.user_id = 'second-admin';
  rerender(page());
  expect(await screen.findByLabelText('API-Schlüssel')).toHaveValue('');
  expect(reads('/api/organizations/legal-assents')).toBe(2);
  expect(reads('/api/auth/second-factor')).toBe(2);
});
