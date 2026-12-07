import { useMutation, useQuery } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import { apiClient } from '@/lib/api/client';
import { notifyPersonBindingChanged } from '@/lib/auth/storage';

interface PersonBindings {
  viewer_person_id: number | null;
  can_manage: boolean;
  accounts: { user_id: number; email: string }[];
  bindings: { user_id: number; person_id: number; email: string; verified: boolean }[];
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
    mutationFn: ({ personId, userId }: { personId: number; userId: number | null }) =>
      userId !== null
        ? apiClient.post<void>(`/person-bindings/${personId}`, { user_id: userId })
        : apiClient.delete<void>(`/person-bindings/${personId}`),
    retry: false,
    // Start a fresh page and query cache under the new visibility policy.
    onSuccess: () => {
      notifyPersonBindingChanged();
      window.location.reload();
    },
  });
}
