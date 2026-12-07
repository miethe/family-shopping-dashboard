import type { Metadata } from 'next';
import Link from 'next/link';
import { PageHeader } from '@/components/layout/PageHeader';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ConnectMac } from './ConnectMac';

export const metadata: Metadata = { title: 'Connect a Mac' };

export default function ConnectPage() {
  return (
    <section className="mx-auto w-full max-w-2xl">
      <PageHeader
        title="Connect a Mac"
        subtitle="Pair the Confetti connector running on your Mac."
        actions={
          <Button asChild variant="outline">
            <Link href="/chat">Open Confetti chat</Link>
          </Button>
        }
      />
      <Card className="mx-4 border-t-4 border-t-[rgb(var(--accent))] md:mx-6">
        <ConnectMac />
      </Card>
    </section>
  );
}
