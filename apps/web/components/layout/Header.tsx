'use client';
import Link from 'next/link';
import { useAuth } from '@/hooks/useAuth';
import { BrandMark } from '@/components/ui/BrandMark';
export function Header() {
  const { user } = useAuth();
  return <header className="club-phone-header">
    <Link href="/dashboard" className="club-brand"><BrandMark size={31}/>Family Gifting</Link>
    <Link href="/people/identity" className="club-user-avatar min-h-[44px] min-w-[44px]" aria-label="Manage person bindings">{user?.email.charAt(0).toUpperCase() || 'Y'}</Link>
  </header>;
}
