import type { CatalogEntry } from '@/types';
import { apiClient } from "./client";
import type { ImportRequestBody } from "@/components/gifting/import-draft";

export const phases = ["considering", "bought", "in_hand", "wrapped", "given"] as const;
export type Phase = (typeof phases)[number];
export const phaseLabel: Record<Phase, string> = {
  considering: "Considering",
  bought: "Bought",
  in_hand: "In hand",
  wrapped: "Wrapped",
  given: "Given",
};
export interface GiftCardData {
  id: number;
  name: string;
  url: string | null;
  price: string | null;
  placement_id: number | null;
  phase: Phase;
  quantity: number;
}
export interface Totals {
  spent: string;
  planned: string;
  purchased_count: number;
  unknown_prices: number;
  phases: Record<Exclude<Phase, "wrapped">, number> & Partial<Record<"wrapped", number>>;
}
export interface Envelope {
  is_own?: boolean;
  spent: string | null;
  planned: string | null;
  purchased_count: number | null;
  unknown_prices: number | null;
  phases: Totals["phases"] | null;
  /** Opaque public id; never the database key. */
  id: string;
  person_id: number;
  person_name: string;
  money_allowance: string | null;
  count_allowance: number | null;
  remaining_money: string | null;
  remaining_count: number | null;
  gifts: GiftCardData[];
}
export interface Occurrence extends Totals {
  id: number;
  occasion_id: number;
  name: string;
  date: string;
  closed: boolean;
  budget_total: string | null;
  allocated: string;
  allowance_over_budget?: string | null;
  gifts_not_given?: number;
  people_without_bought_gifts?: number;
  remaining_money: string | null;
  envelopes: Envelope[];
}
export interface PersonShelf {
  id: number;
  name: string;
  interests: string[];
  ideas: GiftCardData[];
  wishlist: GiftCardData[];
  past_gifts: GiftCardData[];
  occasions: Occurrence[];
}
export interface EventBudget extends Totals {
  occasion_id: number;
  name: string;
  budget_total: string | null;
  allocated: string;
  occurrences: Occurrence[];
}
export interface YearBudget extends Totals {
  year: number;
  allocated: string;
  budget_total: string | null;
  events: EventBudget[];
}
export interface Capture {
  store_ids?: number[];
  brand_id?: number | null;
  name: string;
  url?: string;
  price?: string;
  person_id?: number;
  occurrence_id?: number;
  kind: "ideas" | "wishlist";
}
export type ClosetState = "idea" | "to_buy" | "bought" | "wrapped" | "given";
export interface ClosetGift {
  id: number;
  name: string;
  url: string | null;
  image_url: string | null;
  brand?: CatalogEntry | null;
  price: string | null;
  quantity: number;
  state: ClosetState;
}
export interface ClosetShelf {
  person_id: number;
  person_name: string;
  photo_url: string | null;
  is_own: boolean;
  gifts: ClosetGift[];
}
export interface ClosetData {
  name: string;
  date: string;
  shelves: ClosetShelf[];
}

export interface RollCallPerson {
  person_id: number;
  person_name: string;
  photo_url: string | null;
  is_child: boolean;
  linked?: boolean;
  group: string | null;
  bought: number;
  ideas: number;
  remaining: number;
  target: number;
}
export interface UnmatchedIdea {
  id: number;
  name: string;
  image_url: string | null;
  price: string | null;
}
export interface RollCallData {
  name: string;
  date: string;
  closed: boolean;
  roster?: "planned" | "suggested";
  people: RollCallPerson[];
  suggested_people?: RollCallPerson[];
  ideas: UnmatchedIdea[];
}
export interface MatchReceipt {
  placement_id: number;
  undo_token: string;
}
export interface GiftingAction {
  type: "record_purchase" | "save_idea";
  occurrence_id: number;
  person_id: number;
  name: string;
  quantity: number;
  unit_price: string | null;
  currency: "USD";
}
export interface GiftingActionRequest {
  request_id: string;
  action: GiftingAction;
}
export interface GiftingActionConfirmation extends GiftingActionRequest {
  preview_token: string;
}
export interface GiftingActionPreview extends GiftingActionConfirmation {
  expires_at: string;
  occurrence_name: string;
  occurrence_date: string;
  recipient_name: string;
  phase: "bought" | "considering";
  coverage: {
    target: number;
    bought_before: number;
    bought_after: number;
    ideas_before: number;
    ideas_after: number;
    remaining_before: number;
    remaining_after: number;
  };
}
export interface GiftingActionReceipt {
  receipt_id: string;
  request_id: string;
  type: "record_purchase" | "save_idea";
  occurrence_id: number;
  person_id: number;
  gift_id: number;
  placement_id: number;
  status: "applied" | "undone";
}
export type GroupShape = "per_person" | "shared_pot" | "exchange";
export interface GroupProgress {
  bought: number;
  planned_count: number;
  spent: string;
  planned: string;
}
export interface GroupPerson extends ClosetShelf {
  progress: GroupProgress | null;
  count_target: number | null;
  money_target: string | null;
  covered: boolean | null;
}
export interface RecipientGroup {
  id: string;
  name: string;
  shape: GroupShape;
  is_kids: boolean;
  people: GroupPerson[];
  progress: GroupProgress | null;
  count_target: number | null;
  money_target: string | null;
  unit_count_target: number | null;
  unit_money_target: string | null;
  covered: number | null;
  eligible: number | null;
  fairness: { ahead: string; behind: string; count: number; money: string } | null;
}
export interface RecipientGroupsData {
  name: string;
  date: string;
  closed: boolean;
  budget_total: string | null;
  total: GroupProgress;
  segments: { id: string; name: string; spent: string; planned: string }[];
  groups: RecipientGroup[];
  ungrouped: GroupPerson[];
  candidates: { id: number; name: string; photo_url: string | null }[];
}
export interface RecipientGroupInput {
  name: string;
  shape: GroupShape;
  count_target: number | null;
  money_target: string | null;
  member_ids: number[];
}
export interface ImportProblem {
  key: string | null;
  message: string;
}
export interface ImportRowResult {
  key: string;
  person_id: number | null;
  person_name: string;
  person: "created" | "matched";
  group: string | null;
  planned: boolean;
  gifts_created: number;
  gifts_skipped: number;
}
export interface ImportSummary {
  occurrence_id: number;
  occurrence_name: string;
  people_created: number;
  people_matched: number;
  recipients_planned: number;
  gifts_created: number;
  gifts_skipped: number;
  groups_created: string[];
  groups_extended: string[];
  rows: ImportRowResult[];
  skipped: { key: string; person_name: string; gift_name: string; reason: string }[];
}
export interface ImportPreview {
  ok: boolean;
  problems: ImportProblem[];
  summary: ImportSummary | null;
}
export interface ImportReceipt {
  receipt_id: string;
  request_id: string;
  replayed: boolean;
  summary: ImportSummary;
}
const base = "/gifting";
const rollCallPath = (id: number) => `${base}/occurrences/${id}/roll-call`;
export const giftingApi = {
  occurrences: () => apiClient.get<Occurrence[]>(`${base}/occurrences`),
  occurrence: (id: number) =>
    apiClient.get<Occurrence>(`${base}/occurrences/${id}`),
  closet: (id: number) => apiClient.get<ClosetData>(`${base}/occurrences/${id}/closet`),
  recipientGroups: (id: number, view: "groups" | "budgets" = "groups") =>
    apiClient.get<RecipientGroupsData>(`${base}/occurrences/${id}/${view}`),
  createRecipientGroup: (id: number, input: RecipientGroupInput) =>
    apiClient.post<RecipientGroupsData>(`${base}/occurrences/${id}/groups`, input),
  rollCall: (id: number) => apiClient.get<RollCallData>(rollCallPath(id)),
  planEveryone: (id: number) => apiClient.post<RollCallData>(`${rollCallPath(id)}/plan-everyone`),
  match: (id: number, giftId: number, personId: number) =>
    apiClient.post<MatchReceipt>(`${rollCallPath(id)}/matches`, { gift_id: giftId, person_id: personId }),
  undoMatch: (id: number, receipt: MatchReceipt) =>
    apiClient.post<{ placement_id: number }>(`${rollCallPath(id)}/matches/${receipt.placement_id}/undo`, { undo_token: receipt.undo_token }),
  previewAction: (input: GiftingActionRequest) =>
    apiClient.post<GiftingActionPreview>(`${base}/actions/preview`, input),
  confirmAction: (input: GiftingActionConfirmation) =>
    apiClient.post<GiftingActionReceipt>(`${base}/actions/confirm`, {
      request_id: input.request_id,
      action: input.action,
      preview_token: input.preview_token,
    }),
  previewImport: (input: ImportRequestBody) =>
    apiClient.post<ImportPreview>(`${base}/import/preview`, input),
  confirmImport: (input: ImportRequestBody) =>
    apiClient.post<ImportReceipt>(`${base}/import/confirm`, input),
  undoAction: (receiptId: string) =>
    apiClient.post<GiftingActionReceipt>(`${base}/actions/receipts/${encodeURIComponent(receiptId)}/undo`),
  create: (data: {
    occasion_id: number;
    date: string;
    budget_total?: string;
  }) => apiClient.post<Occurrence>(`${base}/occurrences`, data),
  close: (id: number, closed: boolean) =>
    apiClient.patch<Occurrence>(`${base}/occurrences/${id}`, { closed }),
  allowance: (
    id: number,
    person: number,
    data: { money_allowance: string | null; count_allowance: number | null } | { start_planning: true },
  ) =>
    apiClient.put<Occurrence>(
      `${base}/occurrences/${id}/people/${person}`,
      data,
    ),
  place: (envelope: string, gift: number) =>
    apiClient.post<GiftCardData>(`${base}/envelopes/${encodeURIComponent(envelope)}/gifts`, {
      gift_id: gift,
    }),
  phase: (id: number, phase: Phase) =>
    apiClient.patch(`${base}/gifts/${id}`, { phase }),
  person: (id: number) => apiClient.get<PersonShelf>(`${base}/people/${id}`),
  capture: (data: Capture) =>
    apiClient.post<GiftCardData>(`${base}/ideas`, data),
  ideas: () => apiClient.get<GiftCardData[]>(`${base}/ideas`),
  budgets: (year: number) =>
    apiClient.get<YearBudget>(`${base}/budgets`, { year }),
};
