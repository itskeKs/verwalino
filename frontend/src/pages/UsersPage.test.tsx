import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { api, ApiError, getLastErrorRequestId } from '../api/client';
import { createUser, listUserInvitations, resetUserPassword, updateUser } from '../api/endpoints';
import type { User } from '../api/types';
import { UsersPage } from './UsersPage';

vi.mock('../api/client', async (original) => ({ ...await original<typeof import('../api/client')>(), getLastErrorRequestId: vi.fn() }));

const auth = vi.hoisted(() => ({ role: 'OWNER_ADMIN' }));
const users = vi.hoisted(() => ({ items: [] as User[] }));
vi.mock('../auth/useAuth', () => ({ useAuth: () => ({ session: {
  user_id: 'actor', organization_id: 'organization', role: auth.role,
} }) }));
vi.mock('../api/endpoints', () => ({ createUser: vi.fn(), listUserInvitations: vi.fn(), resetUserPassword: vi.fn(), updateUser: vi.fn() }));
const deployment = vi.hoisted(() => ({ mailAvailable: false }));
vi.mock('../auth/useDeploymentMode', () => ({ useDeploymentMode: () => ({ mode: 'self_hosted', mailAvailable: deployment.mailAvailable }) }));
vi.mock('../hooks/usePagedList', () => ({ usePagedList: () => ({
  items: users.items, loading: false, error: null, nextCursor: null,
  setQuery: vi.fn(), loadMore: vi.fn(), reload: vi.fn(),
}) }));

beforeEach(() => { vi.clearAllMocks(); auth.role = 'OWNER_ADMIN'; users.items = []; deployment.mailAvailable = false; vi.mocked(getLastErrorRequestId).mockReturnValue(null); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe('UsersPage error boundaries', () => {
  it.each([
    new ApiError(422, 'Das Startpasswort erfüllt die Anforderungen nicht.'),
    new TypeError('Netzwerk nicht erreichbar.'),
  ])('shows the real client error without an object or exception prefix: $message', async (error) => {
    vi.mocked(createUser).mockRejectedValueOnce(error);
    const user = userEvent.setup();
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    await user.type(screen.getByLabelText('E-Mail *'), 'team-audit@example.invalid');
    await user.type(screen.getByLabelText('Name'), 'Katharina Muster-Beispielhausen');
    await user.type(screen.getByLabelText('Startpasswort *'), 'SyntheticPassword123!');
    chooseOption(screen.getByRole('combobox', { name: 'Rolle' }), 'READ_ONLY');
    await user.click(screen.getByRole('button', { name: /^Benutzer anlegen$/ }));
    expect(await screen.findByText(error.message, { exact: true })).toBeVisible();
    expect(createUser).toHaveBeenCalledExactlyOnceWith('team-audit@example.invalid', 'SyntheticPassword123!', 'Katharina Muster-Beispielhausen', 'READ_ONLY');
    expect(screen.getByLabelText('E-Mail *')).toHaveValue('team-audit@example.invalid');
    expect(screen.getByLabelText('Name')).toHaveValue('Katharina Muster-Beispielhausen');
    expect(screen.getByLabelText('Startpasswort *')).toHaveValue('SyntheticPassword123!');
    expect(nativeSelect(screen.getByRole('combobox', { name: 'Rolle' }))).toHaveValue('READ_ONLY');
    expect(screen.getByRole('button', { name: /^Benutzer anlegen$/ })).toBeEnabled();
  });

  it('does not expose the creation form to a read-only member', () => {
    auth.role = 'READ_ONLY';
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    expect(screen.queryByRole('button', { name: /^Benutzer anlegen$/ })).not.toBeInTheDocument();
    expect(createUser).not.toHaveBeenCalled();
  });
});

describe('user creation', () => {
  it('keeps visible associated labels after typing and submits the selected role by keyboard while locking pending fields', async () => {
    let resolve!: () => void;
    vi.mocked(createUser).mockImplementationOnce(() => new Promise<void>(done => { resolve = done; }));
    const user = userEvent.setup();
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    const email = screen.getByLabelText('E-Mail *');
    const name = screen.getByLabelText('Name');
    const password = screen.getByLabelText('Startpasswort *');
    const role = screen.getByRole('combobox', { name: 'Rolle' });
    const form = email.closest('form')!;
    await user.click(email);
    await user.type(email, 'team-audit@example.invalid');
    await user.tab(); expect(name).toHaveFocus();
    await user.keyboard('Katharina Muster-Beispielhausen');
    await user.tab(); expect(password).toHaveFocus();
    await user.keyboard('SyntheticPassword123!');
    await user.tab(); expect(role).toHaveFocus();
    chooseOption(role, 'READ_ONLY');
    for (const label of ['E-Mail *', 'Name', 'Startpasswort *', 'Rolle']) {
      expect(within(form).getByText(label, { exact: true })).toBeVisible();
    }
    await user.tab();
    expect(screen.getByRole('button', { name: 'Benutzer anlegen' })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(createUser).toHaveBeenCalledExactlyOnceWith('team-audit@example.invalid', 'SyntheticPassword123!', 'Katharina Muster-Beispielhausen', 'READ_ONLY');
    for (const control of [email, name, password, role, screen.getByRole('button', { name: 'Erstelle…' })]) {
      expect(control).toBeDisabled();
    }
    await act(async () => resolve());
    expect(email).toHaveValue(''); expect(name).toHaveValue(''); expect(password).toHaveValue('');
    expect(nativeSelect(role)).toHaveValue('CLERK');
    expect(screen.getByRole('button', { name: 'Benutzer anlegen' })).toBeEnabled();
  });

  it('retains native email validation and the initial password length limits', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    const email = screen.getByLabelText('E-Mail *');
    const password = screen.getByLabelText('Startpasswort *');
    expect(email).toHaveAttribute('type', 'email'); expect(email).toBeRequired();
    expect(password).toHaveAttribute('type', 'password'); expect(password).toBeRequired();
    expect(password).toHaveAttribute('minlength', '12'); expect(password).toHaveAttribute('maxlength', '128');
    await user.type(email, 'invalid-email');
    await user.type(password, 'SyntheticPassword123!');
    await user.click(screen.getByRole('button', { name: 'Benutzer anlegen' }));
    expect(email).toBeInvalid(); expect(createUser).not.toHaveBeenCalled();
    fireEvent.change(email, { target: { value: 'team-audit@example.invalid' } });
    for (const value of ['short', 'x'.repeat(129)]) {
      fireEvent.change(password, { target: { value } });
      fireEvent.submit(email.closest('form')!);
      expect(within(email.closest('form')!).getByRole('alert')).toHaveTextContent('E-Mail und ein Passwort mit 12 bis 128 Zeichen sind erforderlich.');
      expect(createUser).not.toHaveBeenCalled();
      expect(password).toHaveValue(value);
    }
  });
});


describe('manual problem reports', () => {
  it('explains the bundle, shows the configured link and last error, and downloads only on click', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ support_url: 'https://support.example.org/issues' });
    vi.mocked(getLastErrorRequestId).mockReturnValue('last-error-123456');
    const download = vi.spyOn(api, 'getBlob').mockResolvedValue(new Blob(['archive']));
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:diagnostics'), revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const user = userEvent.setup();
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    await user.click(screen.getByRole('button', { name: 'Problem melden' }));
    expect(await screen.findByRole('dialog', { name: 'Problem melden' })).toBeVisible();
    expect(screen.getByText(/Es wird nichts automatisch gesendet/)).toBeVisible();
    expect(screen.getByText(/Version.*Konfigurationsschlüssel/)).toBeVisible();
    expect(screen.getByText(/Fehlerangaben stammen aus den laufenden API-Prozessen dieses Servers und Ihrer Organisation/)).toBeVisible();
    expect(screen.getByText(/last-error-123456/)).toBeVisible();
    expect(await screen.findByRole('link', { name: 'Problem im Issue-Tracker melden' })).toHaveAttribute('href', 'https://support.example.org/issues');
    expect(download).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Diagnosepaket herunterladen' }));
    expect(download).toHaveBeenCalledExactlyOnceWith('/api/admin/diagnostics', expect.objectContaining({ method: 'POST' }));
    expect(click).toHaveBeenCalledOnce();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:diagnostics');
    click.mockRestore();
  });

  it.each([new ApiError(503, 'Service Unavailable'), new TypeError('Failed to fetch')])('shows a failed download in German and lets the administrator retry: %s', async error => {
    vi.spyOn(api, 'get').mockResolvedValue({ support_url: 'https://github.com/itskeKs/verwalino/issues' });
    vi.spyOn(api, 'getBlob').mockRejectedValue(error);
    const user = userEvent.setup();
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    await user.click(screen.getByRole('button', { name: 'Problem melden' }));
    await user.click(screen.getByRole('button', { name: 'Diagnosepaket herunterladen' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Das Diagnosepaket konnte nicht heruntergeladen werden. Bitte versuchen Sie es erneut.');
    expect(screen.getByRole('button', { name: 'Diagnosepaket herunterladen' })).toBeEnabled();
  });

  it('prevents duplicate requests and drops completion after the dialog is dismissed', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ support_url: 'https://support.example.org/issues' });
    let resolve!: (blob: Blob) => void;
    const pending = new Promise<Blob>(done => { resolve = done; });
    const download = vi.spyOn(api, 'getBlob').mockReturnValue(pending);
    const create = vi.fn();
    vi.stubGlobal('URL', { ...URL, createObjectURL: create, revokeObjectURL: vi.fn() });
    const user = userEvent.setup();
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    await user.click(screen.getByRole('button', { name: 'Problem melden' }));
    await user.click(screen.getByRole('button', { name: 'Diagnosepaket herunterladen' }));
    expect(screen.getByRole('button', { name: 'Diagnosepaket wird erstellt…' })).toBeDisabled();
    await user.keyboard('{Escape}');
    resolve(new Blob(['archive']));
    expect(download).toHaveBeenCalledOnce();
    expect(create).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('hides reporting from non-administrators', () => {
    auth.role = 'CLERK';
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    expect(screen.queryByRole('button', { name: 'Problem melden' })).not.toBeInTheDocument();
  });
});

it('returns focus to the second user edit action after dismissal', async () => {
  users.items = [
    { id: 'first', display_name: 'Anna', email: 'anna@example.invalid', role: 'CLERK', is_active: true },
    { id: 'second', display_name: 'Eva', email: 'eva@example.invalid', role: 'CLERK', is_active: true },
  ];
  const user = userEvent.setup();
  render(<MemoryRouter><UsersPage /></MemoryRouter>);
  const opener = within(screen.getByRole('row', { name: /Eva/ })).getByRole('button', { name: 'Benutzer bearbeiten' });
  opener.focus();
  await user.keyboard('{Enter}');
  const dialog = screen.getByRole('dialog', { name: 'Benutzer bearbeiten' });
  expect(within(dialog).getByText(/Eva · eva@example.invalid/)).toBeVisible();
  const role = within(dialog).getByRole('combobox', { name: 'Rolle' });
  const toggle = within(dialog).getByRole('checkbox', { name: 'Aktiv' });
  const submit = within(dialog).getByRole('button', { name: 'Änderungen speichern' });
  const cancel = within(dialog).getByRole('button', { name: 'Abbrechen' });
  expect(role.closest('.select-caption-stack')).toBeInTheDocument();
  for (const control of [toggle, submit, cancel]) {
    expect(control.closest('.select-caption-column, .select-caption-row, .select-caption-grid, .select-caption-stack')).toBeNull();
  }
  await user.click(toggle);
  const confirmation = within(dialog).getByRole('checkbox', { name: /Deaktivierung bestätigen/ });
  expect(confirmation.closest('.select-caption-column, .select-caption-row, .select-caption-grid, .select-caption-stack')).toBeNull();
  expect(submit).toBeDisabled();
  await user.click(confirmation);
  expect(submit).toBeEnabled();
  await user.click(within(dialog).getByRole('button', { name: 'Abbrechen' }));
  expect(dialog).not.toBeInTheDocument();
  await waitFor(() => expect(opener).toHaveFocus());
});

describe('the result of a change is said', () => {
  const eva: User = { id: 'eva', display_name: 'Eva', email: 'eva@example.invalid', role: 'CLERK', is_active: true };

  it('confirms a created user with the address, until the next edit', async () => {
    vi.mocked(createUser).mockResolvedValueOnce(undefined as never);
    const user = userEvent.setup();
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    await user.type(screen.getByLabelText('E-Mail *'), 'team-audit@example.invalid');
    await user.type(screen.getByLabelText('Startpasswort *'), 'SyntheticPassword123!');
    await user.click(screen.getByRole('button', { name: 'Benutzer anlegen' }));
    const notice = await screen.findByRole('status');
    expect(notice).toHaveTextContent('Benutzer team-audit@example.invalid angelegt.');
    expect(within(notice).getByRole('button', { name: 'Schließen' })).toBeVisible();
    await user.type(screen.getByLabelText('Name'), 'x');
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
  });

  it.each([
    ['Benutzer bearbeiten', 'Änderungen speichern', 'Benutzer eva@example.invalid gespeichert.'],
    ['Passwort zurücksetzen', 'Passwort zurücksetzen', 'Passwort von eva@example.invalid zurückgesetzt.'],
  ])('confirms „%s“ with the address', async (opener, submit, message) => {
    users.items = [eva];
    vi.mocked(updateUser).mockResolvedValue(undefined as never);
    vi.mocked(resetUserPassword).mockResolvedValue(undefined as never);
    const user = userEvent.setup();
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    await user.click(screen.getByRole('button', { name: opener }));
    const dialog = screen.getByRole('dialog');
    if (opener === 'Benutzer bearbeiten') chooseOption(within(dialog).getByRole('combobox', { name: 'Rolle' }), 'READ_ONLY');
    else await user.type(within(dialog).getByLabelText('Neues Passwort'), 'SyntheticPassword123!');
    await user.click(within(dialog).getByRole('button', { name: submit }));
    expect(await screen.findByRole('status')).toHaveTextContent(message);
  });

  it('brings each confirmation into view, also one that replaces a confirmation still standing', async () => {
    users.items = [eva];
    vi.mocked(updateUser).mockResolvedValue(undefined as never);
    vi.mocked(createUser).mockResolvedValueOnce(undefined as never);
    const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
    try {
      const user = userEvent.setup();
      render(<MemoryRouter><UsersPage /></MemoryRouter>);
      // Filled before the other change: pressing „Benutzer anlegen“ afterwards edits no field, so nothing closes the notice.
      await user.type(screen.getByLabelText('E-Mail *'), 'team-audit@example.invalid');
      await user.type(screen.getByLabelText('Startpasswort *'), 'SyntheticPassword123!');
      await user.click(screen.getByRole('button', { name: 'Benutzer bearbeiten' }));
      const dialog = screen.getByRole('dialog');
      chooseOption(within(dialog).getByRole('combobox', { name: 'Rolle' }), 'READ_ONLY');
      await user.click(within(dialog).getByRole('button', { name: 'Änderungen speichern' }));
      const saved = await screen.findByRole('status');
      // The select of the dialog scrolls its own list, so the calls are told apart by their element.
      await waitFor(() => expect(scroll.mock.contexts).toContain(saved));
      const calls = scroll.mock.calls.length;
      await user.click(screen.getByRole('button', { name: 'Benutzer anlegen' }));
      await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Benutzer team-audit@example.invalid angelegt.'));
      await waitFor(() => expect(scroll.mock.contexts.slice(calls)).toContain(screen.getByRole('status')));
    } finally { Reflect.deleteProperty(Element.prototype, 'scrollIntoView'); }
  });

  it('names an unknown role in words, never by its code', () => {
    users.items = [{ ...eva, role: 'AUDITOR' }];
    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    expect(screen.getByRole('cell', { name: 'Unbekannt' })).toBeVisible();
    expect(screen.queryByText('AUDITOR')).not.toBeInTheDocument();
  });
});

it('keeps the problem report to the one scroll area of the dialog', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ support_url: 'https://support.example.org/issues' });
  render(<MemoryRouter><UsersPage /></MemoryRouter>);
  await userEvent.click(screen.getByRole('button', { name: 'Problem melden' }));
  expect(screen.getByRole('dialog').className).not.toMatch(/overflow|max-h/);
});

it('shows a failed load of the invitations with a retry instead of an empty list', async () => {
  deployment.mailAvailable = true;
  vi.mocked(listUserInvitations)
    .mockRejectedValueOnce(new ApiError(503, 'Abruf fehlgeschlagen.'))
    .mockResolvedValue([]);
  render(<MemoryRouter><UsersPage /></MemoryRouter>);
  const card = (await screen.findByRole('heading', { name: 'Offene Einladungen' })).parentElement!;
  expect(await within(card).findByRole('alert')).toHaveTextContent('Abruf fehlgeschlagen.');
  expect(screen.queryByText('Keine offenen Einladungen.')).not.toBeInTheDocument();
  await userEvent.click(within(card).getByRole('button', { name: 'Erneut laden' }));
  expect(await within(card).findByText('Keine offenen Einladungen.')).toBeVisible();
  expect(within(card).queryByRole('alert')).not.toBeInTheDocument();
});

it('says that the invitations are loading before it says that there are none', async () => {
  deployment.mailAvailable = true;
  vi.mocked(listUserInvitations).mockReturnValue(new Promise(() => {}));
  render(<MemoryRouter><UsersPage /></MemoryRouter>);
  const card = (await screen.findByRole('heading', { name: 'Offene Einladungen' })).parentElement!;
  expect(within(card).getByText('Wird geladen …')).toBeVisible();
  expect(screen.queryByText('Keine offenen Einladungen.')).not.toBeInTheDocument();
});

it('keeps the text of the deactivation confirmation one flow beside its box, also with a long address', async () => {
  const address = `${'kollegin'.repeat(6)}@example.invalid`;
  users.items = [{ id: 'eva', display_name: 'Eva', email: address, role: 'CLERK', is_active: true }];
  const user = userEvent.setup();
  render(<MemoryRouter><UsersPage /></MemoryRouter>);
  await user.click(screen.getByRole('button', { name: 'Benutzer bearbeiten' }));
  await user.click(screen.getByRole('checkbox', { name: 'Aktiv' }));
  const label = screen.getByRole('checkbox', { name: /Deaktivierung bestätigen/ }).closest('label')!;
  // In the flex row of a choice label every child is a column of its own: the box and one text.
  expect(label.childNodes).toHaveLength(2);
  expect(label.lastElementChild).toHaveTextContent(`Deaktivierung bestätigen: ${address} verliert den Zugang.`);
});
