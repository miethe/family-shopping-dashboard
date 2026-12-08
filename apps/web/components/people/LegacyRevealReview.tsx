'use client';

import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { apiClient } from '@/lib/api/client';

export interface LegacyRevealCandidate {
  gift_id: number;
  person_id: number;
  gift_name: string;
  person_name: string;
}

type Decision = 'reveal' | 'keep_hidden';

export const legacyRevealKey = ['legacy-reveal-candidates'] as const;

const keyOf = (candidate: LegacyRevealCandidate) => `${candidate.gift_id}:${candidate.person_id}`;

/** Owner-only review of gifts marked received before surprises were protected. */
export function LegacyRevealReview() {
  const queryClient = useQueryClient();
  const candidates = useQuery({
    queryKey: legacyRevealKey,
    queryFn: () => apiClient.get<LegacyRevealCandidate[]>('/gifts/legacy-reveal-candidates'),
    staleTime: 0,
  });
  const openers = useRef(new Map<string, HTMLButtonElement>());
  const heading = useRef<HTMLHeadingElement>(null);
  // A decided item waiting for the list refetch, so focus can follow it once that settles.
  const focusAfter = useRef<{ key: string; index: number; since: number } | null>(null);
  const indexOf = (key: string) =>
    Math.max(0, candidates.data?.findIndex(item => keyOf(item) === key) ?? 0);

  /** Opener if still mounted, else the item now at its position (or the one before), else the heading. */
  const focusNear = (key: string, index: number) => {
    const opener = openers.current.get(key);
    if (opener?.isConnected) return opener.focus();
    const items = queryClient.getQueryData<LegacyRevealCandidate[]>(legacyRevealKey) ?? [];
    const next = items[index] ?? items[index - 1];
    const target = next ? openers.current.get(keyOf(next)) : undefined;
    (target?.isConnected ? target : heading.current)?.focus();
  };
  const decide = useMutation({
    mutationFn: ({ candidate, decision }: { candidate: LegacyRevealCandidate; decision: Decision }) =>
      apiClient.post<void>(
        `/gifts/legacy-reveal-candidates/${candidate.gift_id}/${candidate.person_id}`,
        { decision },
      ),
    retry: false,
    onSuccess: (_, { candidate }) => {
      focusAfter.current = { key: keyOf(candidate), index: indexOf(keyOf(candidate)), since: Date.now() };
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: legacyRevealKey }),
  });
  const [confirming, setConfirming] = useState<LegacyRevealCandidate | null>(null);
  const confirmingIndex = useRef(0);
  const busy = decide.isPending ? decide.variables?.candidate : undefined;
  // While the confirm dialog is open its own content carries the reveal error.
  const error = candidates.error || (confirming ? null : decide.error);
  const revealError = confirming && decide.variables?.decision === 'reveal' ? decide.error : null;

  // Once the refetch after a decision settles (success or failure), place focus again: the
  // decided item may have gone, or a failed refetch may have left it in place.
  const { dataUpdatedAt, errorUpdatedAt, isFetching } = candidates;
  useEffect(() => {
    const pending = focusAfter.current;
    if (!pending || isFetching || Math.max(dataUpdatedAt, errorUpdatedAt) < pending.since) return;
    focusAfter.current = null;
    const active = document.activeElement;
    if (confirming || (active && active !== document.body && active.isConnected)) return;
    focusNear(pending.key, pending.index);
  });

  return (
    <section aria-labelledby="legacy-reveal-heading" className="space-y-2 border-b pb-4">
      <h2 id="legacy-reveal-heading" ref={heading} tabIndex={-1} className="text-lg font-semibold">
        Older received gifts
      </h2>
      <p className="text-sm">
        These were marked received before surprises were protected. Each stays hidden from the
        person it is for until you decide.
      </p>
      {error && <p role="alert">{error.message}</p>}
      {candidates.isPending && <p role="status">Loading gifts to review…</p>}
      {candidates.data?.length === 0 && <p>No older gifts left to review.</p>}
      {candidates.data && candidates.data.length > 0 && (
        <ul className="divide-y">
          {candidates.data.map(candidate => {
            const key = keyOf(candidate);
            const pending = busy !== undefined && keyOf(busy) === key;
            return (
              <li key={key} className="space-y-2 py-3">
                <p className="break-words font-medium">{candidate.gift_name}</p>
                <p className="text-sm">For {candidate.person_name}</p>
                <ul className="space-y-1 text-sm">
                  <li><span className="font-medium">Reveal:</span> {candidate.person_name} can see this
                    gift from now on.</li>
                  <li><span className="font-medium">Keep hidden:</span> it stays a surprise
                    for {candidate.person_name}.</li>
                </ul>
                <div className="flex flex-wrap items-center gap-2">
                  <Button disabled={decide.isPending} isLoading={pending && decide.variables?.decision === 'reveal'}
                    ref={node => { if (node) openers.current.set(key, node); else openers.current.delete(key); }}
                    aria-label={`Reveal ${candidate.gift_name} to ${candidate.person_name}`}
                    onClick={() => {
                      decide.reset();
                      confirmingIndex.current = indexOf(key);
                      setConfirming(candidate);
                    }}>
                    Reveal
                  </Button>
                  <Button variant="outline" disabled={decide.isPending}
                    isLoading={pending && decide.variables?.decision === 'keep_hidden'}
                    aria-label={`Keep ${candidate.gift_name} hidden from ${candidate.person_name}`}
                    onClick={() => decide.mutate({ candidate, decision: 'keep_hidden' })}>
                    Keep hidden
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {confirming && (
        <ConfirmDialog
          open
          onOpenChange={open => { if (!open) setConfirming(null); }}
          onCloseAutoFocus={event => {
            event.preventDefault();
            focusNear(keyOf(confirming), confirmingIndex.current);
          }}
          title={`Reveal to ${confirming.person_name}?`}
          description={<>
            {`${confirming.person_name} will be able to see “${confirming.gift_name}” and its details. `
              + 'Confetti cannot hide it again after this.'}
            {revealError && (
              <span role="alert" className="mt-2 block font-medium text-red-700">
                Not revealed: {revealError.message}
              </span>
            )}
          </>}
          confirmLabel="Reveal"
          cancelLabel="Not now"
          onConfirm={() => decide.mutateAsync({ candidate: confirming, decision: 'reveal' })}
        />
      )}
    </section>
  );
}
