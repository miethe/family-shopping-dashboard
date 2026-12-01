import { useMutation, useQuery } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import { apiClient } from '@/lib/api/client';
import { notifyPersonBindingChanged } from '@/lib/auth/storage';

interface PersonBindings {
  viewer_person_id: number | null;
  bindings: { user_id: number; person_id: number; email: string }[];
}

export function usePersonBindings() {
  const { user } = useAuth();
  return useQuery({
    queryKey: ['person-bindings', user?.id],
    queryFn: () => apiClient.get<PersonBindings>('/person-bindings'),
    enabled: Boolean(user),
    staleTime: 0,
  });
}

export function useChangePersonBinding() {
  return useMutation({
    mutationFn: ({ personId, claim }: { personId: number; claim: boolean }) =>
      claim
        ? apiClient.post<void>(`/person-bindings/${personId}`)
        : apiClient.delete<void>(`/person-bindings/${personId}`),
    retry: false,
    // Start a fresh page and query cache under the new visibility policy.
    onSuccess: () => {
      notifyPersonBindingChanged();
      window.location.reload();
    },
  });
}
