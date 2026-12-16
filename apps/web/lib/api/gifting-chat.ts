import { apiClient } from './client';
import type { GiftingAction, GiftingActionPreview, GiftingActionReceipt } from './gifting';

type ChatAction = { type: 'create_event'; name: string; date: string; occasion_type?: 'holiday' | 'recurring' | 'other' } | GiftingAction | ({ occurrence_id: number } & (
  | { type: 'add_to_group'; person_id: number; group_name: string }
  | { type: 'add_interests'; person_id: number; interests: string[] }
  | { type: 'plan_recipient'; person_id: number; target: number }
  | { type: 'create_recipient'; name: string; target: number }
  | { type: 'set_budget'; person_id: number; amount: string }
  | { type: 'mark_bought'; person_id: number; placement_id: number; unit_price?: string | null }
));

type Selection = { occurrence_id?: number; person_id?: number; target?: number; create?: true };

export interface ChatMessage {
  message: string;
  occurrence_id?: number;
  continuation?: string;
  selection?: Selection;
}

export interface ChatPreview extends Omit<GiftingActionPreview, 'action' | 'phase' | 'coverage'> {
  action: ChatAction;
  phase: GiftingActionPreview['phase'] | null;
  coverage: GiftingActionPreview['coverage'] & { target_before?: number | null };
  group_is_new?: boolean | null;
  interests_added?: string[] | null;
  budget_before: string | null;
  gift_name: string | null;
  gift_quantity: number | null;
  unit_price_before: string | null;
}

export interface ChatReceipt extends Omit<GiftingActionReceipt, 'type' | 'gift_id' | 'placement_id'> {
  type: ChatAction['type'];
  gift_id: number | null;
  placement_id: number | null;
}

export type ChatConfirmation = Pick<ChatPreview, 'request_id' | 'action' | 'preview_token'>;

export interface ChatFollowup {
  kind: 'occurrence' | 'recipient' | 'target' | 'create_recipient';
  continuation: string;
  options: { label: string; selection: Selection }[];
}

export interface ChatReply {
  reply: string;
  preview: ChatPreview | null;
  followup: ChatFollowup | null;
  gift_continuation?: string | null;
}

export const giftingChatApi = {
  message: (input: ChatMessage) => apiClient.post<ChatReply>('/gifting/chat/message', input),
  confirm: ({ request_id, action, preview_token }: ChatConfirmation) =>
    apiClient.post<ChatReceipt>('/gifting/actions/confirm', { request_id, action, preview_token }),
  receipt: (receiptId: string) =>
    apiClient.get<ChatReceipt>(`/gifting/actions/receipts/${encodeURIComponent(receiptId)}`),
  undo: (receiptId: string) =>
    apiClient.post<ChatReceipt>(`/gifting/actions/receipts/${encodeURIComponent(receiptId)}/undo`),
};
