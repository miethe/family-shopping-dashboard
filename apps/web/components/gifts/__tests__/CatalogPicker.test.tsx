import { useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';

import { apiClient } from '@/lib/api/client';
import { useBrandGuess } from '@/hooks/useCatalog';
import type { CatalogEntry } from '@/types';
import { CatalogPicker } from '../CatalogPicker';

afterEach(() => vi.restoreAllMocks());

function mountPicker(content: React.ReactNode, entries: CatalogEntry[]) {
  vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) =>
    path.endsWith('/recents') ? [] : { items: entries, has_more: false }
  );
  render(<QueryClientProvider client={new QueryClient()}>{content}</QueryClientProvider>);
}

test('keeps selected stores while adding a name from More', async () => {
  const user = userEvent.setup();
  const stores = [{ id: 1, name: 'Target' }, { id: 2, name: 'Amazon' }];
  const shop = { id: 3, name: 'Maple Street Toys' };
  const add = vi.spyOn(apiClient, 'post').mockImplementation(async () => {
    stores.push(shop);
    return shop;
  });

  function StoreForm() {
    const [stores, setStores] = useState<number[]>([]);
    return <CatalogPicker kind="store" value={stores} onChange={setStores} />;
  }

  mountPicker(<StoreForm />, stores);
  await user.click(await screen.findByRole('button', { name: 'Target' }));
  await user.click(screen.getByRole('button', { name: 'More stores' }));
  expect(screen.getAllByRole('button').map((button) => button.getAttribute('aria-pressed')))
    .toEqual([null, 'false', 'true']);
  await user.type(screen.getByRole('searchbox'), shop.name);
  await user.click(screen.getByRole('button', { name: 'Add "Maple Street Toys"' }));
  expect(add).toHaveBeenCalledWith('/stores', { name: shop.name });
  await user.click(screen.getByRole('button', { name: 'Back to stores' }));
  expect(await screen.findByRole('button', { name: shop.name })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', { name: 'Target' })).toHaveAttribute('aria-pressed', 'true');
});

test('shows name tiles and keeps an explicit No brand choice', async () => {
  const user = userEvent.setup();
  const entries = [{ id: 1, name: 'LEGO' }, { id: 2, name: 'Crayola', mark_url: null }];

  function BrandForm() {
    const guessed = useBrandGuess('Crayola light-up tracing pad');
    const [choice, setChoice] = useState<number | null | undefined>();
    return <CatalogPicker
      kind="brand" guessed={guessed} value={choice === undefined ? guessed?.id ?? null : choice}
      onChange={setChoice}
    />;
  }

  mountPicker(<BrandForm />, entries);
  const guess = await screen.findByRole('button', { name: 'Crayola from the name' });
  expect(guess).toHaveAttribute('aria-pressed', 'true');
  expect(within(guess).getByText('C')).toBeVisible();
  expect(guess.querySelector('img')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'No brand' }));
  expect(guess).toHaveAttribute('aria-pressed', 'false');
  expect(screen.getByRole('button', { name: 'No brand' })).toHaveAttribute('aria-pressed', 'true');
});
