'use client';

import { useRouter } from 'next/navigation';
import { AddGiftModal } from '@/components/gifts';

export default function NewGiftPage() {
  const router = useRouter();
  return <AddGiftModal isOpen onClose={() => router.push('/gifts')} />;
}
