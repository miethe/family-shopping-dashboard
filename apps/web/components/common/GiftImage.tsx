'use client';

import { useState } from 'react';
import Image from 'next/image';
import { GiftIcon } from '@/components/layout/icons';
import { useMediaSource } from '@/hooks/useMediaSource';
import { cn } from '@/lib/utils';
import type { ClosetState } from '@/lib/api/gifting';
import type { CatalogEntry, GiftStatus } from '@/types';
import { CatalogMark } from './CatalogMark';
import styles from './gift-image.module.css';

interface GiftImageProps {
  src?: string | null;
  alt: string;
  status?: GiftStatus | ClosetState;
  brand?: Pick<CatalogEntry, 'name' | 'mark_url'> | null;
  className?: string;
  imageClassName?: string;
  sizes?: string;
}

export function GiftImage({ src, alt, status, brand, className, imageClassName, sizes }: GiftImageProps) {
  const resolved = useMediaSource(src);
  const [failed, setFailed] = useState<string>();
  const photo = resolved && resolved !== failed ? resolved : undefined;
  const wrapped = status === 'wrapped' || status === 'given';
  const showBrand = brand && (status === 'selected' || status === 'purchased' || status === 'to_buy' || status === 'bought');
  const look = photo ? 'photo' : status === 'idea' ? 'idea' : wrapped ? 'wrapped' : showBrand ? 'brand' : 'plain';

  return (
    <span className={cn(styles.picture, className)} data-look={look}>
      {photo ? (
        <Image src={photo} alt={alt} fill sizes={sizes ?? '100vw'} unoptimized draggable={false}
          className={cn(styles.photo, imageClassName)} onError={() => setFailed(photo)} />
      ) : status === 'idea' ? (
        <span aria-hidden="true" className={`material-symbols-outlined ${styles.bulb}`}>lightbulb</span>
      ) : wrapped ? (
        <span aria-hidden="true" className={styles.parcel}>
          <GiftIcon className={styles.drawing} />
          <span className={styles.tag}>{status === 'given' && '✓'}</span>
        </span>
      ) : showBrand ? (
        <CatalogMark url={brand.mark_url} alt={brand.name} className={styles.mark}
          fallback={<span className={styles.name}>{brand.name}</span>} />
      ) : <GiftIcon className={styles.drawing} />}
    </span>
  );
}
