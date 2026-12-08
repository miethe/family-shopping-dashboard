import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LegacyRevealReview, type LegacyRevealCandidate } from '../LegacyRevealReview';

const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiClient: { get: mocks.get, post: mocks.post } }));

const kite: LegacyRevealCandidate = {
  gift_id: 11, person_id: 21, gift_name: 'Invented kite', person_name: 'Sample Robin',
};
const lamp: LegacyRevealCandidate = {
  gift_id: 12, person_id: 22, gift_name: 'Invented lamp', person_name: 'Sample Jules',
};

function renderReview() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}><LegacyRevealReview /></QueryClientProvider>,
  );
}

beforeEach(() => {
  mocks.get.mockReset();
  mocks.post.mockReset();
});

describe('LegacyRevealReview', () => {
  it('lists each candidate with both consequences', async () => {
    mocks.get.mockResolvedValue([kite, lamp]);
    renderReview();
    expect(await screen.findByText('Invented kite')).toBeVisible();
    expect(screen.getByText('For Sample Robin')).toBeVisible();
    expect(screen.getByText(/Sample Robin can see this gift from now on/)).toBeVisible();
    expect(screen.getByText(/it stays a surprise\s+for Sample Jules/)).toBeVisible();
    expect(mocks.get).toHaveBeenCalledWith('/gifts/legacy-reveal-candidates');
  });

  it('shows the empty state when nothing is left', async () => {
    mocks.get.mockResolvedValue([]);
    renderReview();
    expect(await screen.findByText('No older gifts left to review.')).toBeVisible();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('keeps a gift hidden in one step and refreshes the list', async () => {
    mocks.get.mockResolvedValueOnce([kite, lamp]).mockResolvedValue([kite]);
    mocks.post.mockResolvedValue(undefined);
    renderReview();
    fireEvent.click(await screen.findByRole('button', { name: 'Keep Invented lamp hidden from Sample Jules' }));
    await waitFor(() => expect(mocks.post).toHaveBeenCalledExactlyOnceWith(
      '/gifts/legacy-reveal-candidates/12/22', { decision: 'keep_hidden' },
    ));
    await waitFor(() => expect(screen.queryByText('Invented lamp')).not.toBeInTheDocument());
    expect(screen.getByText('Invented kite')).toBeVisible();
  });

  it('reveals only after an explicit confirm, and cancel sends nothing', async () => {
    mocks.get.mockResolvedValueOnce([kite]).mockResolvedValue([]);
    mocks.post.mockResolvedValue(undefined);
    renderReview();
    const reveal = await screen.findByRole('button', { name: 'Reveal Invented kite to Sample Robin' });

    fireEvent.click(reveal);
    let dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Reveal to Sample Robin?')).toBeVisible();
    expect(within(dialog).getByText(/cannot hide it again/)).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Not now' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(mocks.post).not.toHaveBeenCalled();

    fireEvent.click(reveal);
    dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reveal' }));
    await waitFor(() => expect(mocks.post).toHaveBeenCalledExactlyOnceWith(
      '/gifts/legacy-reveal-candidates/11/21', { decision: 'reveal' },
    ));
    expect(await screen.findByText('No older gifts left to review.')).toBeVisible();
  });

  it('shows the error and keeps the candidate when a decision fails', async () => {
    mocks.get.mockResolvedValue([kite]);
    mocks.post.mockRejectedValue(new Error('Household owner required'));
    renderReview();
    fireEvent.click(await screen.findByRole('button', { name: 'Keep Invented kite hidden from Sample Robin' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Household owner required');
    expect(screen.getByText('Invented kite')).toBeVisible();
  });
});
