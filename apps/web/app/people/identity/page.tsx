'use client';

import { useQuery } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { useChangePersonBinding, usePersonBindings } from '@/hooks/usePersonBindings';
import { personApi } from '@/lib/api/endpoints';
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
  const people = useQuery({ queryKey: ['person-binding-choices'], queryFn: loadPeople });
  const change = useChangePersonBinding();
  const claimData = claims.data;
  const bindings = new Map(claimData?.bindings.map(binding => [binding.person_id, binding]));
  const error = claims.error || people.error || change.error;

  return (
    <section className="mx-auto w-full max-w-xl space-y-4 p-4">
      <h1 className="text-2xl font-semibold">Tell Confetti who you are</h1>
      <p>Choose your person to keep gifts meant for you a surprise.</p>
      {error && <p role="alert">{error.message}</p>}
      {(claims.isPending || people.isPending) && <p role="status">Loading people…</p>}
      {claimData && people.data && (
        <ul className="divide-y">
          {people.data.map(person => {
            const binding = bindings.get(person.id);
            const isViewer = claimData.viewer_person_id === person.id;
            return (
              <li key={person.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div className="min-w-0">
                  <p className="font-medium">{person.display_name}</p>
                  {binding && <p className="break-all text-sm">{isViewer ? 'Your account' : binding.email}</p>}
                </div>
                {binding ? (
                  <Button variant="outline" className="min-h-[44px]" disabled={change.isPending}
                    aria-label={`Undo binding for ${person.display_name}`}
                    onClick={() => change.mutate({ personId: person.id, claim: false })}>
                    Undo binding
                  </Button>
                ) : claimData.viewer_person_id === null && (
                  <Button className="min-h-[44px]" disabled={change.isPending}
                    aria-label={`This is me, ${person.display_name}`}
                    onClick={() => change.mutate({ personId: person.id, claim: true })}>
                    This is me
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
