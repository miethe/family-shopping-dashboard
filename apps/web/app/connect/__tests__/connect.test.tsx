import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { setRecipientPreview, storeToken } from '@/lib/auth/storage';
import Page from '../page';

const mocks = vi.hoisted(() => ({
  useAuth: vi.fn(),
  usePersonBindings: vi.fn(),
  post: vi.fn(),
}));
vi.mock('@/hooks/useAuth', () => ({ useAuth: mocks.useAuth }));
vi.mock('@/hooks/usePersonBindings', () => ({ usePersonBindings: mocks.usePersonBindings }));
vi.mock('@/lib/api/client', () => ({ apiClient: { post: mocks.post } }));

const email = 'apple-viewer@example.test';
const code = 'ABCDEFGH2345';

function reviewCode() {
  fireEvent.change(screen.getByRole('textbox', { name: 'Pairing code' }), {
    target: { value: code.toLowerCase() },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Review pairing' }));
}

beforeEach(() => {
  mocks.post.mockReset();
  mocks.useAuth.mockReturnValue({ user: { id: 17, email }, token: 'synthetic-session' });
  mocks.usePersonBindings.mockReturnValue({
    isFetchedAfterMount: true,
    data: {
      viewer_person_id: 31,
      bindings: [{ user_id: 17, person_id: 31, verified: true }],
    },
  });
  storeToken('synthetic-session', 300);
});

describe('Mac connector approval', () => {
  it('posts a reviewed code only after explicit approval and shows confirmation', async () => {
    mocks.post.mockResolvedValue(undefined);
    render(<Page />);
    expect(screen.getByText(email)).toBeVisible();
    reviewCode();
    expect(screen.getByText(code)).toBeVisible();
    expect(mocks.post).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Approve pairing' }));
    expect(await screen.findByText(/Pairing approved\./)).toBeVisible();
    expect(mocks.post).toHaveBeenCalledExactlyOnceWith('/gifting/chat/pair/approve', { code });
    expect(screen.getByRole('link', { name: 'Open Confetti chat' })).toHaveAttribute('href', '/chat');
  });

  it('rejects a review when the live account token changed before approval', () => {
    render(<Page />);
    reviewCode();
    storeToken('different-synthetic-session', 300);
    fireEvent.click(screen.getByRole('button', { name: 'Approve pairing' }));

    expect(mocks.post).not.toHaveBeenCalled();
    expect(screen.queryByText(code)).not.toBeInTheDocument();
  });

  it('clears pending review and ignores a late result after a viewer change', async () => {
    let completeApproval!: () => void;
    mocks.post.mockReturnValue(new Promise<void>(resolve => { completeApproval = resolve; }));
    render(<Page />);
    reviewCode();
    fireEvent.click(screen.getByRole('button', { name: 'Approve pairing' }));
    expect(mocks.post).toHaveBeenCalledTimes(1);

    fireEvent(window, new StorageEvent('storage', {
      key: 'person_binding_changed',
      storageArea: window.localStorage,
    }));
    await act(async () => completeApproval());
    expect(screen.queryByText(code)).not.toBeInTheDocument();
    expect(screen.queryByText(/Pairing approved\./)).not.toBeInTheDocument();
  });

  it('withholds pairing for read-only recipient preview and unverified bindings', () => {
    setRecipientPreview({ accessToken: 'synthetic-preview', personName: 'Viewer', expiresAt: Date.now() + 10000 });
    const { unmount } = render(<Page />);
    expect(screen.queryByRole('textbox', { name: 'Pairing code' })).not.toBeInTheDocument();
    unmount();

    setRecipientPreview(null);
    mocks.usePersonBindings.mockReturnValue({
      isFetchedAfterMount: true,
      data: {
        viewer_person_id: 31,
        bindings: [{ user_id: 17, person_id: 31, verified: false }],
      },
    });
    render(<Page />);
    expect(screen.queryByRole('textbox', { name: 'Pairing code' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open account links' })).toHaveAttribute('href', '/people/identity');
  });
});
