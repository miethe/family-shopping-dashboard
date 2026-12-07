import { render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ProtectedRoute } from '../ProtectedRoute';
import { setRecipientPreview } from '@/lib/auth/storage';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/events/23/closet',
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ isAuthenticated: true, loading: false }),
}));

vi.mock('@/hooks/usePersonBindings', () => ({
  usePersonBindings: () => ({ data: { can_manage: true, viewer_person_id: 1 } }),
}));

afterEach(() => sessionStorage.clear());

it('shows the link to start a preview for the owner and labels an active preview', () => {
  const { rerender } = render(<ProtectedRoute><h1>Present Closet</h1></ProtectedRoute>);
  expect(screen.getByRole('link', { name: 'Account links and viewer preview' })).toHaveAttribute(
    'href', '/people/identity',
  );

  setRecipientPreview({
    accessToken: 'synthetic-preview', personName: 'Synthetic recipient',
    expiresAt: Date.now() + 60_000,
  });
  rerender(<ProtectedRoute><h1>Present Closet</h1></ProtectedRoute>);
  expect(screen.getByRole('status')).toHaveTextContent('Viewing as Synthetic recipient (read-only)');
  expect(screen.getByRole('button', { name: 'End preview' })).toBeVisible();
  expect(screen.getByRole('heading', { name: 'Present Closet' })).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Account links and viewer preview' })).toBeNull();
});

it('removes the protected view from the page when a preview is expired', () => {
  setRecipientPreview({
    accessToken: 'synthetic-expired-preview', personName: 'Synthetic recipient',
    expiresAt: Date.now() - 1_000,
  });
  render(<ProtectedRoute><h1>Present Closet</h1></ProtectedRoute>);
  expect(screen.getByRole('status')).toHaveTextContent('Recipient preview expired');
  expect(screen.queryByRole('heading', { name: 'Present Closet' })).toBeNull();
  expect(screen.getByRole('button', { name: 'End preview' })).toBeVisible();
});
