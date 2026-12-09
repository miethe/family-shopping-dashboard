import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import Page from '../page';

const mocks = vi.hoisted(() => ({
  usePersonBindings: vi.fn(),
  get: vi.fn(),
  post: vi.fn(),
  list: vi.fn(),
}));
vi.mock('@/hooks/usePersonBindings', () => ({
  usePersonBindings: mocks.usePersonBindings,
  useChangePersonBinding: () => ({ mutate: vi.fn(), isPending: false, error: null }),
}));
vi.mock('@/lib/api/client', () => ({ apiClient: { get: mocks.get, post: mocks.post } }));
vi.mock('@/lib/api/endpoints', () => ({ personApi: { list: mocks.list } }));

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><Page /></QueryClientProvider>);
}

beforeEach(() => {
  mocks.get.mockReset();
  mocks.list.mockReset();
  mocks.list.mockResolvedValue({ items: [{ id: 21, display_name: 'Sample Robin' }], next_cursor: null });
});

describe('Account links page legacy review', () => {
  it('shows the owner the review section', async () => {
    mocks.usePersonBindings.mockReturnValue({
      data: { viewer_person_id: null, can_manage: true, accounts: [], bindings: [] },
    });
    mocks.get.mockResolvedValue([]);
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Older received gifts' })).toBeVisible();
    expect(await screen.findByText('No older gifts left to review.')).toBeVisible();
    expect(mocks.get).toHaveBeenCalledWith('/gifts/legacy-reveal-candidates');
  });

  it('never renders or requests it for a non-owner', async () => {
    mocks.usePersonBindings.mockReturnValue({
      data: { viewer_person_id: 21, can_manage: false, accounts: [], bindings: [] },
    });
    renderPage();
    expect(await screen.findByText('Gift visibility follows your linked person.')).toBeVisible();
    await waitFor(() => expect(mocks.get).not.toHaveBeenCalled());
    expect(screen.queryByRole('heading', { name: 'Older received gifts' })).not.toBeInTheDocument();
  });
});
