'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useAuth } from '@/hooks/useAuth';
import { getRecipientPreview, setRecipientPreview } from '@/lib/auth/storage';
import { usePersonBindings } from '@/hooks/usePersonBindings';

interface ProtectedRouteProps {
  children: React.ReactNode;
}

/**
 * Client-side route protection component
 * Redirects unauthenticated users to login page
 */
export function ProtectedRoute({ children }: ProtectedRouteProps) {
  const { isAuthenticated, loading } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const { data } = usePersonBindings();
  const preview = isAuthenticated ? getRecipientPreview() : null;
  const expiresAt = preview?.expiresAt;
  const [previewExpired, setPreviewExpired] = useState(false);

  useEffect(() => {
    if (expiresAt === undefined) return;
    const expiry = window.setTimeout(() => setPreviewExpired(true), expiresAt - Date.now());
    return () => window.clearTimeout(expiry);
  }, [expiresAt]);

  useEffect(() => {
    if (!loading && !isAuthenticated) {
      router.push('/login');
    }
  }, [isAuthenticated, loading, router]);

  // Show loading state while checking auth
  if (loading) {
    return (
      <div className="flex h-screen-safe items-center justify-center">
        <div className="text-gray-600">Loading...</div>
      </div>
    );
  }

  // Show nothing while redirecting
  if (!isAuthenticated) {
    return null;
  }

  const expired = previewExpired || (expiresAt !== undefined && expiresAt <= Date.now());
  return <>
    {preview && (
      <div className="flex flex-wrap items-center justify-center gap-3 border-b px-4 py-2" role="status">
        <span>{expired ? 'Recipient preview expired' : `Viewing as ${preview.personName} (read-only)`}</span>
        <button type="button" className="min-h-[44px] font-semibold underline" onClick={() => {
          setRecipientPreview(null);
          window.location.replace('/people/identity');
        }}>
          End preview
        </button>
      </div>
    )}
    {!preview && data && (data.can_manage || data.viewer_person_id === null) && pathname !== '/people/identity' && (
      <div className="flex justify-center border-b px-4">
        <Link href="/people/identity" className="inline-flex min-h-[44px] items-center font-semibold underline">
          {data.can_manage ? 'Account links and viewer preview' : 'Account link'}
        </Link>
      </div>
    )}
    {!expired && children}
  </>;
}
