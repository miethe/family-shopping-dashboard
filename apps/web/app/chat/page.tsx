import type { Metadata } from 'next';
import { GiftingChat } from '@/components/gifting/GiftingChat';

export const metadata: Metadata = { title: 'Chat with Confetti' };

export default async function Page({ searchParams }: {
  searchParams: Promise<{ event?: string | string[] }>;
}) {
  const { event } = await searchParams;
  const id = typeof event === 'string' && /^\d+$/.test(event) ? Number(event) : 0;
  return <GiftingChat key={id} initialEvent={Number.isSafeInteger(id) && id > 0 ? id : undefined} />;
}
