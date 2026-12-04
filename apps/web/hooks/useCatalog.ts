import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiClient } from '@/lib/api/client';
import type { CatalogEntry } from '@/types';
import type { PaginatedResponse } from '@/lib/api/types';

export type CatalogKind = 'store' | 'brand';

export function useCatalogDirectory(kind: CatalogKind) {
  return useQuery({
    queryKey: ['catalog', kind, 'directory'],
    queryFn: async () => {
      const entries: CatalogEntry[] = [];
      let cursor: number | null = null;
      do {
        const page: PaginatedResponse<CatalogEntry> = await apiClient.get(`/${kind}s`, {
          cursor, limit: 100,
        });
        entries.push(...page.items);
        cursor = page.has_more ? page.next_cursor ?? null : null;
      } while (cursor !== null);
      return entries;
    },
  });
}

export function useCatalogRecents(kind: CatalogKind) {
  return useQuery({
    queryKey: ['catalog', kind, 'recents'],
    queryFn: () => apiClient.get<CatalogEntry[]>(`/${kind}s/recents`),
    staleTime: 0,
    gcTime: 0,
  });
}

export function useCreateCatalogEntry(kind: CatalogKind) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => apiClient.post<CatalogEntry>(`/${kind}s`, { name }),
    onSuccess: (entry) => {
      queryClient.setQueryData<CatalogEntry[]>(['catalog', kind, 'directory'], (entries) => [
        ...(entries ?? []).filter((item) => item.id !== entry.id), entry,
      ]);
      queryClient.invalidateQueries({ queryKey: ['catalog', kind] });
      if (kind === 'store') queryClient.invalidateQueries({ queryKey: ['stores'] });
    },
  });
}

export function useBrandGuess(giftName: string): CatalogEntry | undefined {
  const { data } = useCatalogDirectory('brand');
  const name = giftName.toLowerCase();
  return data?.reduce<CatalogEntry | undefined>((best, entry) => {
    const candidate = entry.name.toLowerCase();
    return name.includes(candidate) && (!best || candidate.length > best.name.length)
      ? entry : best;
  }, undefined);
}
