'use client';

import type { StoreMinimal } from '@/types';
import { CatalogPicker } from './CatalogPicker';

export interface StoreMultiSelectProps {
  value: number[];
  onChange: (ids: number[]) => void;
  stores?: StoreMinimal[];
}

export function StoreMultiSelect({ value, onChange, stores }: StoreMultiSelectProps) {
  return <CatalogPicker kind="store" value={value} onChange={onChange} initial={stores} />;
}
