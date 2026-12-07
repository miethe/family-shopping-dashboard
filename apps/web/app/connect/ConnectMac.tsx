'use client';

import { type FormEvent, type ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/hooks/useAuth';
import { usePersonBindings } from '@/hooks/usePersonBindings';
import { apiClient } from '@/lib/api/client';
import { getRecipientPreview, getToken, isViewerStorageChange } from '@/lib/auth/storage';

const pairingCodePattern = /^[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{12}$/;
type PairingStep = 'entry' | 'review' | 'approving' | 'approved' | 'revoked';

export function ConnectMac() {
  const { user, token } = useAuth();
  const bindings = usePersonBindings();
  const personId = bindings.data?.viewer_person_id;
  const hasVerifiedBinding = bindings.data?.bindings.some(binding =>
    binding.user_id === user?.id && binding.person_id === personId && binding.verified
  );

  if (!user || !token) return null;

  return (
    <div className="space-y-5">
      {getRecipientPreview() ? (
        <p role="status">End recipient preview to approve a pairing.</p>
      ) : bindings.isError ? (
        <div className="space-y-3">
          <p role="alert">Confetti couldn’t verify your account link.</p>
          <Button type="button" variant="outline" onClick={() => void bindings.refetch()}>
            Try again
          </Button>
        </div>
      ) : !bindings.isFetchedAfterMount ? (
        <p role="status">Checking your account link…</p>
      ) : !hasVerifiedBinding ? (
        <div className="space-y-2">
          <p>Pairing requires a verified person link for your account.</p>
          <Button asChild variant="outline">
            <Link href="/people/identity">Open account links</Link>
          </Button>
        </div>
      ) : (
        <PairingForm key={`${user.id}:${personId}:${token}`} email={user.email} token={token} />
      )}
    </div>
  );
}

function PairingForm({ email, token }: { email: string; token: string }) {
  const [step, setStep] = useState<PairingStep>('entry');
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const request = useRef<symbol | null>(null);
  const revoked = useRef(false);
  const reviewHeading = useRef<HTMLHeadingElement>(null);

  const revokeReview = useCallback(() => {
    revoked.current = true;
    request.current = null;
    setCode('');
    setError('');
    setStep('revoked');
  }, []);

  useEffect(() => {
    function onStorage(event: StorageEvent) {
      if (event.storageArea === window.localStorage && isViewerStorageChange(event.key)) {
        revokeReview();
      }
    }

    window.addEventListener('storage', onStorage);
    window.addEventListener('pagehide', revokeReview);
    return () => {
      request.current = null;
      window.removeEventListener('storage', onStorage);
      window.removeEventListener('pagehide', revokeReview);
    };
  }, [revokeReview]);

  useEffect(() => {
    if (step === 'review') reviewHeading.current?.focus();
  }, [step]);

  function checkSession() {
    if (revoked.current) return false;
    if (getToken() === token && !getRecipientPreview()) return true;
    revokeReview();
    return false;
  }

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!checkSession()) return;
    const normalized = code.trim().toUpperCase();
    if (!pairingCodePattern.test(normalized)) {
      setError('Enter the 12-character code shown on your Mac.');
      return;
    }
    setCode(normalized);
    setError('');
    setStep('review');
  }

  async function approve() {
    if (step !== 'review' || request.current || !checkSession()) return;
    const approval = Symbol();
    request.current = approval;
    setError('');
    setStep('approving');

    try {
      await apiClient.post<void>('/gifting/chat/pair/approve', { code });
      if (request.current !== approval || !checkSession()) return;
      setCode('');
      setStep('approved');
    } catch {
      if (request.current !== approval || !checkSession()) return;
      setError('Confetti couldn’t approve this code. Check it or start a new pairing on your Mac.');
      setStep('review');
    } finally {
      if (request.current === approval) request.current = null;
    }
  }

  if (step === 'revoked') {
    return <p role="status">This viewer session ended. Reopen Connect a Mac to review a code again.</p>;
  }

  let content: ReactNode;
  if (step === 'approved') {
    content = (
      <div role="status" className="space-y-1">
        <p className="font-semibold">Pairing approved.</p>
        <p>Return to the connector terminal on your Mac to finish.</p>
      </div>
    );
  } else if (step === 'review' || step === 'approving') {
    content = (
      <section className="space-y-4" aria-labelledby="pairing-review">
        <h2 id="pairing-review" ref={reviewHeading} tabIndex={-1} className="text-lg font-semibold">
          Review pairing
        </h2>
        <p>Match this code to the one on your Mac. Approval gives the connector temporary access to Confetti gifting tools as the account above.</p>
        <p>
          <code className="inline-block rounded-medium bg-[rgb(var(--subtle))] px-3 py-2 text-lg tracking-widest">
            {code}
          </code>
        </p>
        {error && <p role="alert" className="text-sm text-[rgb(var(--cranberry))]">{error}</p>}
        <div className="flex flex-wrap gap-2">
          <Button type="button" isLoading={step === 'approving'} onClick={() => void approve()}>
            Approve pairing
          </Button>
          <Button type="button" variant="outline" disabled={step === 'approving'} onClick={() => {
            setError('');
            setStep('entry');
          }}>
            Change code
          </Button>
        </div>
      </section>
    );
  } else {
    content = (
      <form method="post" onSubmit={review} className="space-y-4">
        <Input
          label="Pairing code"
          helperText="Enter the 12 characters shown in the connector terminal on your Mac."
          error={error || undefined}
          value={code}
          onChange={event => {
            setCode(event.target.value);
            setError('');
          }}
          autoCapitalize="characters"
          autoComplete="off"
          autoCorrect="off"
          spellCheck={false}
          className="font-mono tracking-widest"
        />
        <Button type="submit">Review pairing</Button>
      </form>
    );
  }

  return (
    <div className="space-y-5">
      <div className="rounded-medium bg-[rgb(var(--accent-soft))] px-4 py-3">
        <p className="text-sm text-[rgb(var(--muted))]">Signed in as</p>
        <p className="break-all font-semibold">{email}</p>
      </div>
      {content}
    </div>
  );
}
