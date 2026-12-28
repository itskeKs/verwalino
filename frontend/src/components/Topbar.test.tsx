/**
 * Tests for T14: Password change dialog in Topbar.
 *
 * Tests the password change dialog component:
 * - Dialog opens/closes correctly
 * - Password confirmation validation
 * - API integration (mocked)
 * - Error handling
 * - Logout on success
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { Topbar } from './Topbar';
import * as endpoints from '../api/endpoints';
import { AuthProvider } from '../auth/AuthContext';
import { ApiError } from '../api/client';
import { MemoryRouter } from 'react-router-dom';

// Mock all API endpoints used by AuthProvider and Topbar
vi.mock('../api/endpoints', () => ({
  changePassword: vi.fn(),
  getCurrentSession: vi.fn(),
  logout: vi.fn(),
  login: vi.fn(),
}));

// Session object matching LoginResponse shape
const TEST_SESSION = {
  user_id: '00000000-0000-0000-0000-000000000001',
  organization_id: '00000000-0000-0000-0000-000000000002',
  role: 'OWNER_ADMIN',
};

describe('T14: Password Change Dialog', () => {
  const mockChangePassword = vi.mocked(endpoints.changePassword);
  const mockGetCurrentSession = vi.mocked(endpoints.getCurrentSession);
  const mockLogout = vi.mocked(endpoints.logout);

  beforeEach(() => {
    vi.clearAllMocks();
    // AuthProvider calls getCurrentSession on mount — return a valid session
    // so the session button area renders with the password button.
    mockGetCurrentSession.mockResolvedValue(TEST_SESSION);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  function renderWithAuth(children: React.ReactNode) {
    return render(
      <MemoryRouter><AuthProvider>
        {children}
      </AuthProvider></MemoryRouter>
    );
  }

  it.each([['OWNER_ADMIN', 'Inhaber/Admin'], ['CLERK', 'Sachbearbeiter:in'], ['READ_ONLY', 'Lesender Benutzer']])(
    'names the role %s as the users page does', async (role, label) => {
      mockGetCurrentSession.mockResolvedValue({ ...TEST_SESSION, role } as never);
      renderWithAuth(<Topbar onToggleSidebar={() => {}} />);
      expect(await screen.findByText(label)).toBeInTheDocument();
    });

  it('should open password dialog when button is clicked', async () => {
    mockChangePassword.mockResolvedValue(undefined);

    renderWithAuth(<Topbar onToggleSidebar={() => {}} />);

    // Wait for the password button to appear (indicates AuthProvider has loaded)
    const passwordButton = await screen.findByRole('button', { name: 'Passwort ändern' });

    // Click to open dialog
    await act(async () => {
      fireEvent.click(passwordButton);
    });

    // Dialog should be open with password fields
    expect(screen.getByLabelText('Aktuelles Passwort')).toBeInTheDocument();
    expect(screen.getByLabelText('Neues Passwort')).toBeInTheDocument();
    expect(screen.getByLabelText('Neues Passwort bestätigen')).toBeInTheDocument();
  });

  it('should show error when passwords do not match', async () => {
    mockChangePassword.mockResolvedValue(undefined);

    renderWithAuth(<Topbar onToggleSidebar={() => {}} />);

    const passwordButton = await screen.findByRole('button', { name: 'Passwort ändern' });

    // Open dialog
    await act(async () => {
      fireEvent.click(passwordButton);
    });

    // Fill in fields with non-matching passwords
    await act(async () => {
      fireEvent.change(screen.getByLabelText('Aktuelles Passwort'), {
        target: { value: 'currentPass123' },
      });
      fireEvent.change(screen.getByLabelText('Neues Passwort'), {
        target: { value: 'newPass456!' },
      });
      fireEvent.change(screen.getByLabelText('Neues Passwort bestätigen'), {
        target: { value: 'differentPass789!' },
      });
      // Submit
      const saveButton = screen.getByRole('button', { name: 'Passwort ändern' });
      fireEvent.click(saveButton);
    });

    // Should show error about passwords not matching
    await waitFor(() => {
      expect(screen.getByText('Neue Passwörter stimmen nicht überein.')).toBeInTheDocument();
      expect(mockChangePassword).not.toHaveBeenCalled();
    });
  });

  async function submitPasswords(confirm: string) {
    renderWithAuth(<Topbar onToggleSidebar={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Passwort ändern' }));
    fireEvent.change(screen.getByLabelText('Aktuelles Passwort'), { target: { value: 'currentPass123' } });
    fireEvent.change(screen.getByLabelText('Neues Passwort'), { target: { value: 'NewPassword456!' } });
    fireEvent.change(screen.getByLabelText('Neues Passwort bestätigen'), { target: { value: confirm } });
    fireEvent.click(screen.getByRole('button', { name: 'Passwort ändern' }));
  }

  // A notice above the fields would push them down under the cursor: it stands between the last field and the buttons.
  it('puts a refusal after the last field and before the buttons', async () => {
    mockChangePassword.mockRejectedValue(new ApiError(401, 'unauthorized'));
    await submitPasswords('NewPassword456!');
    const notice = await screen.findByRole('alert');
    const repeat = screen.getByLabelText('Neues Passwort bestätigen');
    const footer = screen.getByRole('button', { name: 'Abbrechen' });
    expect(repeat.compareDocumentPosition(notice) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(notice.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(repeat).not.toHaveAttribute('aria-invalid');
  });

  it('marks the repeat field while the passwords do not match', async () => {
    await submitPasswords('differentPass789!');
    const repeat = screen.getByLabelText('Neues Passwort bestätigen');
    expect(repeat).toHaveAttribute('aria-invalid', 'true');
    expect(repeat).toHaveAccessibleDescription('Neue Passwörter stimmen nicht überein.');
    expect(screen.getByLabelText('Neues Passwort')).not.toHaveAttribute('aria-invalid');
  });

  it.each([
    [new ApiError(422, 'validation failed'), 'Neues Passwort erfüllt die Anforderungen nicht.'],
    [new TypeError('Failed to fetch'), 'Passwort konnte nicht geändert werden. Bitte erneut versuchen.'],
  ])('shows a safe error for %s', async (failure, message) => {
    mockChangePassword.mockRejectedValue(failure);
    renderWithAuth(<Topbar onToggleSidebar={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Passwort ändern' }));
    fireEvent.change(screen.getByLabelText('Aktuelles Passwort'), { target: { value: 'currentPass123' } });
    fireEvent.change(screen.getByLabelText('Neues Passwort'), { target: { value: 'NewPassword456!' } });
    fireEvent.change(screen.getByLabelText('Neues Passwort bestätigen'), { target: { value: 'NewPassword456!' } });
    fireEvent.click(screen.getByRole('button', { name: 'Passwort ändern' }));
    expect(await screen.findByText(message as string)).toBeInTheDocument();
    expect(mockLogout).not.toHaveBeenCalled();
  });

  it('should call changePassword API with correct parameters', async () => {
    // A successful change logs out 1500 ms later and nothing cancels that timer. On a fake clock it
    // ends with this test instead of calling logout in a later one.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockChangePassword.mockResolvedValue(undefined);

    renderWithAuth(<Topbar onToggleSidebar={() => {}} />);

    const passwordButton = await screen.findByRole('button', { name: 'Passwort ändern' });

    // Open dialog
    await act(async () => {
      fireEvent.click(passwordButton);
    });

    // Fill in matching passwords
    await act(async () => {
      fireEvent.change(screen.getByLabelText('Aktuelles Passwort'), {
        target: { value: 'currentPass123' },
      });
      fireEvent.change(screen.getByLabelText('Neues Passwort'), {
        target: { value: 'newPass456!' },
      });
      fireEvent.change(screen.getByLabelText('Neues Passwort bestätigen'), {
        target: { value: 'newPass456!' },
      });
      // Submit
      const saveButton = screen.getByRole('button', { name: 'Passwort ändern' });
      fireEvent.click(saveButton);
    });

    await waitFor(() => {
      expect(mockChangePassword).toHaveBeenCalledWith({
        old_password: 'currentPass123',
        new_password: 'newPass456!',
      });
    });
    // The success path signs out after 1.5 s: wait for it, or the timer reaches the next test.
    await waitFor(() => expect(mockLogout).toHaveBeenCalled(), { timeout: 3000 });
  });

  it('should handle API 401 error gracefully', async () => {
    mockChangePassword.mockRejectedValue(new ApiError(401, 'Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut.'));

    renderWithAuth(<Topbar onToggleSidebar={() => {}} />);

    const passwordButton = await screen.findByRole('button', { name: 'Passwort ändern' });

    // Open dialog
    await act(async () => {
      fireEvent.click(passwordButton);
    });

    // Fill in matching passwords
    await act(async () => {
      fireEvent.change(screen.getByLabelText('Aktuelles Passwort'), {
        target: { value: 'currentPass123' },
      });
      fireEvent.change(screen.getByLabelText('Neues Passwort'), {
        target: { value: 'newPass456!' },
      });
      fireEvent.change(screen.getByLabelText('Neues Passwort bestätigen'), {
        target: { value: 'newPass456!' },
      });
      // Submit
      const saveButton = screen.getByRole('button', { name: 'Passwort ändern' });
      fireEvent.click(saveButton);
    });

    // Should show error about wrong password
    await waitFor(() => {
      expect(screen.getByText('Altes Passwort ist falsch.')).toBeInTheDocument();
    });
  });

  it('should call logout on successful password change', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockChangePassword.mockResolvedValue(undefined);

    renderWithAuth(<Topbar onToggleSidebar={() => {}} />);

    const passwordButton = await screen.findByRole('button', { name: 'Passwort ändern' });

    // Open dialog
    await act(async () => {
      fireEvent.click(passwordButton);
    });

    // Fill in matching passwords
    await act(async () => {
      fireEvent.change(screen.getByLabelText('Aktuelles Passwort'), {
        target: { value: 'currentPass123' },
      });
      fireEvent.change(screen.getByLabelText('Neues Passwort'), {
        target: { value: 'newPass456!' },
      });
      fireEvent.change(screen.getByLabelText('Neues Passwort bestätigen'), {
        target: { value: 'newPass456!' },
      });
      // Submit
      const saveButton = screen.getByRole('button', { name: 'Passwort ändern' });
      fireEvent.click(saveButton);
    });

    // The logout follows the success message after 1500 ms.
    await act(() => vi.advanceTimersByTimeAsync(1500));
    expect(mockLogout).toHaveBeenCalledTimes(1);
  });
});
