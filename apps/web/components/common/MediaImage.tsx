'use client';

import NextImage, { type ImageProps } from 'next/image';
import { useMediaSource } from '@/hooks/useMediaSource';

export default function MediaImage({ src, unoptimized, ...props }: ImageProps) {
  const resolved = useMediaSource(typeof src === 'string' ? src : undefined);
  const displaySource = typeof src === 'string' ? resolved : src;
  if (!displaySource) return null;
  return (
    <NextImage
      {...props}
      src={displaySource}
      unoptimized={unoptimized || resolved?.startsWith('blob:')}
    />
  );
}
