'use client';

import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { LegacyRevealReview } from '@/components/people/LegacyRevealReview';
import { Button } from '@/components/ui/button';
import { useChangePersonBinding, usePersonBindings } from '@/hooks/usePersonBindings';
import { apiClient } from '@/lib/api/client';
import { personApi } from '@/lib/api/endpoints';
import { setRecipientPreview } from '@/lib/auth/storage';
import type { Person } from '@/types';

async function loadPeople() {
  const people: Person[] = [];
  let cursor: number | undefined;
  do {
    const page = await personApi.list({ cursor, limit: 100 });
    people.push(...page.items);
    cursor = page.next_cursor ?? undefined;
  } while (cursor !== undefined);
  return people;
}

export default function PersonIdentityPage() {
  const claims = usePersonBindings();
  const claimData = claims.data;
  const people = useQuery({
    queryKey: ['person-binding-choices'],
    queryFn: loadPeople,
    enabled: claimData?.can_manage === true,
  });
  const change = useChangePersonBinding();
  const [accounts, setAccounts] = useState<Record<number, string>>({});
  const preview = useMutation({
    mutationFn: (person: Person) =>
      apiClient.post<{ access_token: string; expires_in: number }>(`/person-bindings/${person.id}/preview`),
    onSuccess: ({ access_token, expires_in }, person) => {
      setRecipientPreview({
        accessToken: access_token,
        personName: person.display_name,
        expiresAt: Date.now() + expires_in * 1000,
      });
      window.location.replace('/events');
    },
  });
  const bindings = new Map(claimData?.bindings.map(binding => [binding.person_id, binding]));
  const error = claims.error || people.error || change.error || preview.error;

  return (
    <section className="mx-auto w-full max-w-2xl space-y-4 p-4">
      <h1 className="text-2xl font-semibold">Account links and viewer preview</h1>
      {error && <p role="alert">{error.message}</p>}
      {(claims.isPending || (claimData?.can_manage && people.isPending)) &&
        <p role="status">Loading people…</p>}
      {claimData && !claimData.can_manage && (
        <p>{claimData.viewer_person_id === null
          ? 'Ask the household owner to link your account to your person.'
          : 'Gift visibility follows your linked person.'}</p>
      )}
      {claimData?.can_manage && <LegacyRevealReview />}
      {claimData?.can_manage && people.data && (
        <ul className="divide-y">
          {people.data.map(person => {
            const binding = bindings.get(person.id);
            const selectedAccount = accounts[person.id] ?? '';
            return (
              <li key={person.id} className="space-y-2 py-3">
                <p className="font-medium">{person.display_name}</p>
                {binding && <p className="break-all text-sm">
                  {binding.email}{binding.verified ? '' : ' · Needs verification'}
                </p>}
                <div className="flex flex-wrap items-center gap-2">
                  {binding ? (
                    <>
                      {!binding.verified && <Button disabled={change.isPending}
                        onClick={() => change.mutate({ personId: person.id, userId: binding.user_id })}>
                        Verify link
                      </Button>}
                      <Button variant="outline" disabled={change.isPending}
                        onClick={() => change.mutate({ personId: person.id, userId: null })}>
                        Remove link
                      </Button>
                    </>
                  ) : (
                    <>
                      <select className="min-h-[44px] rounded border bg-background px-2"
                        aria-label={`Account for ${person.display_name}`} value={selectedAccount}
                        onChange={event => setAccounts(previous => ({ ...previous, [person.id]: event.target.value }))}>
                        <option value="">Choose an account</option>
                        {claimData.accounts
                          .filter(account => !claimData.bindings.some(link => link.user_id === account.user_id))
                          .map(account => <option key={account.user_id} value={account.user_id}>
                            {account.email}
                          </option>)}
                      </select>
                      <Button disabled={change.isPending || !selectedAccount} onClick={() =>
                        change.mutate({ personId: person.id, userId: Number(selectedAccount) })}>
                        Link account
                      </Button>
                    </>
                  )}
                  <Button variant="outline" disabled={preview.isPending}
                    onClick={() => preview.mutate(person)}>
                    View as {person.display_name}
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
