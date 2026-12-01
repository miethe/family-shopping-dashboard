'use client';

import { useEffect } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useAuth } from '@/hooks/useAuth';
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

  return <>
    {data?.viewer_person_id === null && pathname !== '/people/identity' && (
      <div className="flex justify-center border-b px-4">
        <Link href="/people/identity" className="inline-flex min-h-[44px] items-center font-semibold underline">
          Tell Confetti who you are
        </Link>
      </div>
    )}
    {children}
  </>;
}
