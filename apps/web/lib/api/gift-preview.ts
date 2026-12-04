import type { CatalogEntry } from '@/types';
import { apiClient } from './client';

export interface GiftLinkPreview {
  status: 'preview';
  title: string | null;
  image_url: string | null;
  price: string | null;
  price_unsure: boolean;
  currency: string | null;
  store: CatalogEntry | null;
  brand_guess: CatalogEntry | null;
  url: string;
}

export type GiftLinkResult = GiftLinkPreview | {
  status: 'shop_refused';
  url: string;
  reason: string;
};

export function previewGiftLink(url: string) {
  return apiClient.post<GiftLinkResult>('/gifts/preview', { url });
}

export function pulledPrice(price: string, currency: string | null, unsure: boolean) {
  const amount = currency === 'USD' ? `$${price}` : [currency, price].filter(Boolean).join(' ');
  return `${unsure ? 'about ' : ''}${amount}`;
}
