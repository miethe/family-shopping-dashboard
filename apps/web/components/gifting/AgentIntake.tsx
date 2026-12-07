"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiClient } from "@/lib/api/client";
import { giftingApi, type GiftingActionPreview, type RollCallData } from "@/lib/api/gifting";
import { getRecipientPreview, getToken } from "@/lib/auth/storage";
import { invalidateGiftingQueries } from "@/hooks/useGifting";
import { useAuth } from "@/hooks/useAuth";
import { Button } from "@/components/ui/button";
import { parseIntake, requestId, resolveRecipient, validateDetails, type IntakeDraft } from "./agent-intake";
import { intakeRecovery, type IntakeRecovery } from "./intake-recovery";

type EventProps = { id: number; data: RollCallData };
const sectionClass = "my-5 min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm";
const fieldClass = "mt-1 block min-h-11 w-full rounded-lg border p-2 text-base";
const verb = { record_purchase: "Record purchase", save_idea: "Save idea" };
const secureRecoveryMessage = "Open the dashboard over HTTPS to confirm with retry and Undo protection.";
const blockedStorageMessage = "Confirmation needs browser session storage for retry and Undo. Allow site storage and try again.";

function isHumanSession(token: string) {
  return !getRecipientPreview() && getToken() === token;
}

async function verifiedViewer(userId: number, token: string) {
  if (!isHumanSession(token)) return null;
  const claims = await apiClient.get<{
    viewer_person_id: number | null;
    bindings: { user_id: number; person_id: number; verified: boolean }[];
  }>("/person-bindings");
  return isHumanSession(token) && claims.viewer_person_id != null && claims.bindings.some(
    row => row.user_id === userId && row.person_id === claims.viewer_person_id && row.verified,
  ) ? `${userId}:${claims.viewer_person_id}` : null;
}

export function AgentIntake(props: EventProps) {
  const { user, token, loading } = useAuth();
  const queryClient = useQueryClient();
  const viewerKey = ["intake-viewer", user?.id];
  const human = !loading && !!user && !!token && isHumanSession(token);
  const viewer = useQuery({
    queryKey: viewerKey,
    queryFn: () => verifiedViewer(user!.id, token!),
    enabled: human,
    staleTime: 0,
    refetchOnMount: "always",
  });
  if (human && viewer.isFetchedAfterMount && !viewer.isError && viewer.data) {
    return <IntakeForm key={`${props.id}:${viewer.data}`} {...props} token={token} viewer={viewer.data}
      checkViewer={async () => {
        const fresh = await verifiedViewer(user.id, token);
        if (fresh !== viewer.data) queryClient.setQueryData(viewerKey, fresh);
        return fresh === viewer.data && isHumanSession(token);
      }} />;
  }
  return <section aria-label="Confetti intake" className={sectionClass}>
    <h2 className="font-serif text-2xl">Tell Confetti</h2>
    {human && viewer.isError ? <Button type="button" variant="outline" onClick={() => void viewer.refetch()}>
      Retry viewer check
    </Button> : <p className="mt-1 text-sm text-slate-600">
      {loading || (human && !viewer.isFetchedAfterMount)
        ? "Checking your viewer…"
        : getRecipientPreview() ? "Exit recipient preview to add gifts." : "Sign in with a verified person link to add gifts."}
    </p>}
  </section>;
}

function IntakeForm({ id, data, token, viewer, checkViewer }: EventProps & {
  token: string;
  viewer: string;
  checkViewer: () => Promise<boolean>;
}) {
  const inputId = useId();
  const [text, setText] = useState("");
  const [draft, setDraft] = useState<IntakeDraft | null>(null);
  const [personId, setPersonId] = useState("");
  const [preview, setPreview] = useState<GiftingActionPreview | null>(null);
  const [recovery, setRecovery] = useState<IntakeRecovery | null>(null);
  const [message, setMessage] = useState("");
  const [issue, setIssue] = useState("");
  const [storageWarning, setStorageWarning] = useState(false);
  const [busy, setBusy] = useState<"preview" | "confirm" | "undo" | null>(null);
  const inFlight = useRef(false);
  const mounted = useRef(false);
  const previewRegion = useRef<HTMLDivElement>(null);
  const revision = useRef(0);
  const queryClient = useQueryClient();
  const store = useMemo(() => intakeRecovery(id, viewer, token), [id, viewer, token]);
  const secureRecovery = globalThis.isSecureContext !== false && !!globalThis.crypto?.subtle;

  const roster = data.roster === "suggested" ? [] : data.people;
  const person = roster.find(row => String(row.person_id) === personId);
  const visible = (id: number) => roster.some(row => row.person_id === id);

  useEffect(() => {
    let current = true;
    mounted.current = true;
    setRecovery(null);
    void store.load().then(result => {
      if (current && isHumanSession(token)) setRecovery(result);
    });
    return () => {
      current = false;
      mounted.current = false;
    };
  }, [store, token]);

  useEffect(() => {
    if (preview) previewRegion.current?.focus();
  }, [preview]);

  function invalidatePreview() {
    revision.current += 1;
    setPreview(null);
    setIssue("");
    setMessage("");
  }

  function interpret() {
    invalidatePreview();
    setDraft(null);
    setPersonId("");
    try {
      const proposal = parseIntake(text);
      const selected = resolveRecipient(data, proposal.recipient);
      setDraft(proposal);
      setPersonId(selected.personId);
      setIssue(selected.message || (proposal.quantity ? "" : "Choose the quantity before previewing."));
    } catch (error) {
      setIssue((error as Error).message);
    }
  }

  function editDraft(next: IntakeDraft) {
    invalidatePreview();
    setDraft(next);
  }

  const isCurrent = () => mounted.current && isHumanSession(token);

  async function save(next: IntakeRecovery) {
    setRecovery(next);
    const saved = await store.save(next, isCurrent);
    if (isCurrent()) setStorageWarning(!saved);
  }

  async function run(operation: NonNullable<typeof busy>, work: () => Promise<void>, options: {
    onError?: (error: unknown, attempted: boolean) => void | Promise<void>;
    prepare?: () => Promise<boolean>;
  } = {}) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(operation);
    setIssue("");
    setMessage("");
    let attempted = false;
    try {
      if (options.prepare && !await options.prepare()) return;
      if (!navigator.onLine) throw new Error("You’re offline. Reconnect and try again.");
      if (!await checkViewer()) {
        invalidatePreview();
        setDraft(null);
        setText("");
        setRecovery(null);
        setIssue("Your viewer changed. Reload the event to continue.");
        return;
      }
      if (!isCurrent()) return;
      attempted = true;
      await work();
    } catch (error) {
      if (isCurrent()) {
        if (options.onError) await options.onError(error, attempted);
        else setIssue(error instanceof Error ? error.message : "The request failed. Try again.");
      }
    } finally {
      setBusy(null);
      inFlight.current = false;
    }
  }

  function requestPreview() {
    if (!draft || !person || data.closed) return;
    const validation = validateDetails(draft);
    if (validation) {
      setIssue(validation);
      return;
    }
    const version = revision.current;
    void run("preview", async () => {
      if (version !== revision.current) return;
      const result = await giftingApi.previewAction({
        request_id: requestId(),
        action: {
          type: draft.type, occurrence_id: id, person_id: person.person_id,
          name: draft.name.trim(), quantity: Number(draft.quantity),
          unit_price: draft.unit_price || null, currency: "USD",
        },
      });
      if (version !== revision.current || !isHumanSession(token)) return;
      setPreview(result);
      setDraft({
        type: result.action.type, recipient: result.action.person_id, name: result.action.name,
        quantity: String(result.action.quantity), unit_price: result.action.unit_price ?? "",
      });
    }, {
      onError: error => {
        if (version === revision.current) setIssue((error as Error).message);
      },
    });
  }

  function confirmOnce() {
    if (!recovery || !secureRecovery) return;
    const pending = recovery.pending ?? (preview && {
      request_id: preview.request_id, preview_token: preview.preview_token, action: preview.action,
    });
    if (!pending || !visible(pending.action.person_id) || (!recovery.pending && data.closed)) return;

    const recipientName = preview?.recipient_name ??
      roster.find(row => row.person_id === pending.action.person_id)?.person_name;
    void run("confirm", async () => {
      const result = await giftingApi.confirmAction(pending);
      if (!isCurrent()) return;
      setDraft(null);
      setPreview(null);
      setText("");
      const receipt = result.status === "applied" ? {
        receipt_id: result.receipt_id, person_id: result.person_id, type: result.type,
      } : undefined;
      // Save the receipt before repainting event data. A reload during this
      // update can still recover by retrying the exact pending confirmation.
      await save({ receipt });
      setMessage(result.status === "undone"
        ? "The intake change was already undone."
        : `${pending.action.name} ${result.type === "record_purchase" ? "recorded as bought" : "saved as an idea"} for ${recipientName ?? "the selected recipient"}.`);
      await invalidateGiftingQueries(queryClient);
    }, {
      // Preserve the confirmed intent even when the viewer check is temporarily offline.
      prepare: async () => {
        const next = { ...recovery, pending };
        const saved = await store.save(next, isCurrent);
        if (!isCurrent()) return false;
        if (!saved) {
          setIssue(blockedStorageMessage);
          return false;
        }
        setRecovery(next);
        setStorageWarning(false);
        return true;
      },
      onError: async (error, attempted) => {
        if (attempted && error instanceof ApiError && (
          (error.statusCode === 404 && error.code === "NOT_FOUND") ||
          (error.statusCode === 409 && error.code === "CONFLICT") ||
          (error.statusCode === 422 && error.code === "VALIDATION_ERROR")
        )) {
          setPreview(null);
          await save({ receipt: recovery.receipt });
          setIssue(error.message || "The action is unavailable. Review the event and preview again.");
        } else {
          setIssue("Confirmation couldn’t be verified. Retry the same confirmation to recover its receipt.");
        }
      },
    });
  }

  function undoReceipt() {
    if (!recovery?.receipt || !visible(recovery.receipt.person_id) || data.closed) return;
    const { receipt } = recovery;
    void run("undo", async () => {
      const result = await giftingApi.undoAction(receipt.receipt_id);
      if (!isCurrent()) return;
      if (result.status === "undone") {
        await save({});
        setMessage("The intake change was undone.");
        await invalidateGiftingQueries(queryClient);
      }
    }, {
      onError: async (error, attempted) => {
        if (attempted && error instanceof ApiError && error.statusCode === 404 && error.code === "NOT_FOUND") {
          await save({});
        }
        setIssue((error as Error).message);
      },
    });
  }

  const pending = recovery?.pending;
  const receipt = recovery?.receipt;
  const pendingVisible = pending && visible(pending.action.person_id);
  const writing = !recovery || !!pending || busy === "confirm" || busy === "undo";
  const locked = writing || data.closed;
  if (!isHumanSession(token)) return null;

  return <section aria-label="Confetti intake" className={sectionClass}>
    <h2 className="font-serif text-2xl">Tell Confetti</h2>
    <p className="mt-1 text-sm text-slate-600">Type or dictate one purchase or idea, or paste a JSON proposal. You’ll review it before saving.</p>
    {!secureRecovery && <p className="mt-2 text-sm">{secureRecoveryMessage}</p>}
    {data.closed && <p className="mt-2 text-sm">Reopen this event to add gifts or undo a change.</p>}
    <label className="mt-3 block text-sm font-medium" htmlFor={inputId}>What should I add?</label>
    <textarea id={inputId} rows={2} maxLength={8192} value={text} disabled={locked}
      onChange={event => {
        invalidatePreview();
        setDraft(null);
        setPersonId("");
        setText(event.target.value);
      }}
      placeholder="I bought a puzzle for Robin for $18" className="mt-1 min-h-12 w-full rounded-lg border p-3 text-base" />
    <Button type="button" className="mt-2" onClick={interpret} disabled={locked || !text.trim()}>Review</Button>
    {draft && <div className="mt-3 space-y-3 rounded-xl bg-slate-50 p-3" aria-label="Editable preview">
      <fieldset disabled={locked} className="min-w-0 space-y-3">
        <legend className="font-medium">Edit the proposed change</legend>
        <label className="block text-sm">Action<select className={fieldClass} value={draft.type}
          onChange={event => editDraft({ ...draft, type: event.target.value as IntakeDraft["type"] })}>
          <option value="record_purchase">{verb.record_purchase}</option><option value="save_idea">{verb.save_idea}</option>
        </select></label>
        <label className="block text-sm">Gift name<input className={fieldClass} value={draft.name}
          onChange={event => editDraft({ ...draft, name: event.target.value })} /></label>
        <label className="block text-sm">Recipient<select className={fieldClass} value={person ? personId : ""}
          onChange={event => { invalidatePreview(); setPersonId(event.target.value); }}>
          <option value="">Choose a planned person</option>
          {roster.map(row => <option key={row.person_id} value={row.person_id}>
            {row.person_name}{roster.some(other => other.person_id !== row.person_id && other.person_name.toLowerCase() === row.person_name.toLowerCase())
              ? ` · ${[row.group, `ID ${row.person_id}`].filter(Boolean).join(" · ")}` : ""}
          </option>)}
        </select></label>
        <div className="grid grid-cols-2 gap-3">
          <label className="min-w-0 text-sm">Quantity<input className={fieldClass} inputMode="numeric" value={draft.quantity}
            onChange={event => editDraft({ ...draft, quantity: event.target.value })} /></label>
          <label className="min-w-0 text-sm">Unit price (USD)<input className={fieldClass} inputMode="decimal" value={draft.unit_price}
            placeholder="Unknown" onChange={event => editDraft({ ...draft, unit_price: event.target.value })} /></label>
        </div>
      </fieldset>
      {preview && <div ref={previewRegion} tabIndex={-1} className="break-words rounded-lg border bg-white p-3" aria-label="Server preview">
        <p><strong>{verb[preview.action.type]}</strong> · {preview.action.name}</p>
        <p>{preview.recipient_name} · {preview.occurrence_name} · {preview.occurrence_date}</p>
        <p>Quantity {preview.action.quantity} · {preview.action.unit_price === null ? "Unit price unknown" : `${preview.action.currency} ${preview.action.unit_price} per unit`}</p>
        <p className="mt-2 text-sm">{preview.coverage.bought_before} bought → {preview.coverage.bought_after}; {preview.coverage.ideas_before} ideas → {preview.coverage.ideas_after}; {preview.coverage.remaining_before} remaining → {preview.coverage.remaining_after} (target {preview.coverage.target}).</p>
        <p className="mt-1 text-xs text-slate-600">Preview expires {new Date(preview.expires_at).toLocaleTimeString()}.</p>
        {!pending && <Button type="button" className="mt-2" onClick={confirmOnce} disabled={locked || !person || !secureRecovery}>
          {busy === "confirm" ? "Confirming…" : "Confirm once"}
        </Button>}
      </div>}
      <div className="flex flex-wrap gap-2">
        {!preview && <Button type="button" onClick={requestPreview} disabled={locked || !person || busy === "preview"}>
          {busy === "preview" ? "Checking…" : "Preview exact change"}
        </Button>}
        {preview && !pending && <Button type="button" variant="outline" disabled={locked}
          onClick={invalidatePreview}>Discard preview</Button>}
        {!pending && <Button type="button" variant="outline" disabled={writing} onClick={() => {
          invalidatePreview();
          setDraft(null);
          setText("");
          setMessage("Cancelled. Nothing was added.");
        }}>Cancel</Button>}
      </div>
    </div>}
    {pendingVisible && <div className="mt-3 space-y-2">
      <p role="status">{issue || (busy === "confirm"
        ? "Checking the confirmation…"
        : "A confirmation is awaiting its receipt. Retry to recover the result.")}</p>
      <Button type="button" onClick={confirmOnce} disabled={!!busy || !secureRecovery}>
        {busy === "confirm" ? "Confirming…" : "Retry confirmation"}
      </Button>
    </div>}
    {pending && !pendingVisible && <div className="mt-3 space-y-2">
      <p>The recipient is no longer on this event’s plan. This confirmation can’t be retried here.</p>
      <Button type="button" variant="outline" disabled={!!busy} onClick={() => void save({ receipt })}>
        Dismiss recovery
      </Button>
    </div>}
    {receipt && !pending && visible(receipt.person_id) && <div className="mt-3 flex flex-wrap items-center gap-3">
      <p>{receipt.type === "record_purchase" ? "Purchase receipt available." : "Idea receipt available."}</p>
      <Button type="button" variant="outline" onClick={undoReceipt} disabled={!!busy || data.closed}>{busy === "undo" ? "Undoing…" : "Undo"}</Button>
    </div>}
    {issue && !pendingVisible && <p role="alert" className="mt-2 text-sm text-red-700">{issue}</p>}
    {message && <p role="status" className="mt-2 break-words text-sm">{message}</p>}
    {storageWarning && <p className="mt-2 text-sm">This browser couldn’t save recovery. Keep this tab open for retry or undo.</p>}
  </section>;
}
