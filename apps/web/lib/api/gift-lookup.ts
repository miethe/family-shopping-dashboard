import type { CatalogEntry } from '@/types';
import { apiClient } from './client';

export type LookupStatus = 'off' | 'available' | 'premium_required';

export interface LookupOffer {
  store: CatalogEntry | string;
  price: string;
  price_unsure: boolean;
  currency: string | null;
  url: string;
}

export interface LookupResults {
  status: 'results';
  pictures: string[];
  seen_at: LookupOffer[];
  looked_up_at: string;
}

export type LookupTarget = number | { name: string; brand_id?: number; store_id?: number };

export function lookupAvailability() {
  return apiClient.get<{ status: LookupStatus }>('/gifts/lookup');
}

export function lookupGift(target: LookupTarget) {
  return typeof target === 'number'
    ? apiClient.post<LookupResults | { status: 'premium_required' }>(`/gifts/${target}/lookup`)
    : apiClient.post<LookupResults | { status: 'premium_required' }>('/gifts/lookup', target);
}
