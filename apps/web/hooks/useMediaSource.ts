'use client';

import { useEffect, useState } from 'react';
import { getRecipientPreview, getToken } from '@/lib/auth/storage';

const apiBase = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8030/api/v1';

function uploadPath(source: string | null | undefined): string | undefined {
  if (!source) return undefined;
  try {
    if (typeof window === 'undefined') return source.startsWith('/uploads/') ? source : undefined;
    const apiOrigin = new URL(apiBase, window.location.origin).origin;
    const url = new URL(source, apiOrigin);
    if (!/^\/uploads\/[a-z0-9_-]+\.(jpg|jpeg|png|gif|webp|heic|heif)$/i.test(url.pathname)) {
      return undefined;
    }
    const isLegacyUpload = /^\/uploads\/[a-f0-9]{32}\./i.test(url.pathname);
    return url.origin === apiOrigin || isLegacyUpload ? url.pathname : undefined;
  } catch {
    return undefined;
  }
}

export function useMediaSource(source: string | null | undefined): string | undefined {
  const path = uploadPath(source);
  const token = path ? getRecipientPreview()?.accessToken ?? getToken() : null;
  const [loaded, setLoaded] = useState<{ path: string; token: string; url: string }>();

  useEffect(() => {
    if (!path || !token) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    // Always fetch through the configured API, including when an old record used a CDN URL.
    const origin = new URL(apiBase, window.location.origin).origin;
    void fetch(new URL(path, origin), {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      redirect: 'error',
      signal: controller.signal,
    }).then(async (response) => {
      if (!response.ok) return;
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setLoaded({ path, token, url: objectUrl });
    }).catch(() => {
      // Keep the caller's fallback when the image is unavailable.
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path, token]);

  if (!path) return source ?? undefined;
  return loaded?.path === path && loaded.token === token ? loaded.url : undefined;
}
