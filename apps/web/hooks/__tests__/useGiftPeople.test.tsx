import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import type { PropsWithChildren } from 'react';
import { expect, it, vi } from 'vitest';
import { useAttachPeopleToGift, useDetachPersonFromGift } from '../useGifts';

vi.mock('@/lib/api/endpoints', () => ({
  giftApi: {
    attachPeople: vi.fn(async () => [2, 3]),
    detachPerson: vi.fn(async () => []),
  },
}));

it.each(['attach', 'detach'] as const)('keeps a valid gift in the cache after %s', async (action) => {
  const client = new QueryClient();
  const key = ['gifts', 1];
  const gift = { id: 1, name: 'Invented kite', person_ids: [2] };
  client.setQueryData(key, gift);
  const { result } = renderHook(() => ({
    attach: useAttachPeopleToGift(1),
    detach: useDetachPersonFromGift(1),
  }), {
    wrapper: ({ children }: PropsWithChildren) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });

  await act(async () => {
    if (action === 'attach') {
      await result.current.attach.mutateAsync([3]);
    } else {
      await result.current.detach.mutateAsync(2);
    }
  });

  expect(client.getQueryData(key)).toEqual(gift);
  expect(client.getQueryState(key)?.isInvalidated).toBe(true);
});
