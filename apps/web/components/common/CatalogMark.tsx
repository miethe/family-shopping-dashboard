'use client';

import { useState, type ReactNode } from 'react';
import { apiClient } from '@/lib/api/client';

export function CatalogMark({ url, alt, className, fallback }: {
  url?: string | null;
  alt: string;
  className?: string;
  fallback: ReactNode;
}) {
  const [failed, setFailed] = useState<string>();
  if (!url || !/^\/catalog-marks\/[a-f0-9]{64}\.png$/.test(url) || failed === url) {
    return fallback;
  }

  // Catalog marks are PNGs served by the instance.
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={apiClient.urlFor(url)} alt={alt} className={className} onError={() => setFailed(url)} />;
}
