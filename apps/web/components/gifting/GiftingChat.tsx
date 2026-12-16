'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { useAuth } from '@/hooks/useAuth';
import { invalidateGiftingQueries, useOccurrences } from '@/hooks/useGifting';
import { usePersonBindings } from '@/hooks/usePersonBindings';
import { ApiError } from '@/lib/api/client';
import { giftingChatApi } from '@/lib/api/gifting-chat';
import type { ChatConfirmation, ChatMessage, ChatPreview, ChatReceipt, ChatReply } from '@/lib/api/gifting-chat';
import type { Occurrence } from '@/lib/api/gifting';
import { readChatEvent, rememberChatEvent } from '@/lib/auth/chat-event';
import { getRecipientPreview, getToken } from '@/lib/auth/storage';
import { DictateButton } from './DictateButton';
import { chatRecovery } from './chat-recovery';
import { dateLabel, money } from './shared';
import styles from './gifting-chat.module.css';

const actionLabels: Record<ChatPreview['action']['type'], string> = {
  create_recipient: 'Create and add recipient',
  create_event: 'Create event',
  add_to_group: 'Add recipient to group',
  add_interests: 'Add interests',
  plan_recipient: 'Add recipient to the plan',
  save_idea: 'Save gift idea',
  record_purchase: 'Record purchased gift',
  mark_bought: 'Mark existing gift as bought',
  set_budget: 'Update recipient budget',
};

function Review({ preview }: { preview: ChatPreview }) {
  const { action, coverage } = preview;
  const planning = action.type === 'plan_recipient' || action.type === 'create_recipient';
  const existingGift = action.type === 'mark_bought';
  const gift = 'name' in action && action.type !== 'create_recipient' && action.type !== 'create_event' ? action.name : preview.gift_name;
  const intake = ['create_event', 'add_to_group', 'add_interests'].includes(action.type);
  const quantity = 'quantity' in action ? action.quantity : preview.gift_quantity;
  return <>
    <h2 id="chat-review">Review change</h2>
    <p className={styles.actionTitle}>{actionLabels[action.type]}</p>
    {action.type !== 'create_event' && <p>{preview.recipient_name} · {preview.occurrence_name} · {dateLabel(preview.occurrence_date)}</p>}
    <dl className={styles.changes}>
      {action.type === 'create_event' && <>
        <div><dt>Event</dt><dd>{action.name}</dd></div>
        <div><dt>Date</dt><dd>{dateLabel(action.date)}</dd></div>
      </>}
      {action.type === 'add_to_group' && <div><dt>Group</dt><dd>{action.group_name} · {preview.group_is_new ? 'New group' : 'Existing group'}</dd></div>}
      {action.type === 'add_interests' && <div><dt>Interests to add</dt><dd>{preview.interests_added?.join(', ')}</dd></div>}
      {gift && <div><dt>Gift</dt><dd>{gift}</dd></div>}
      {quantity != null && <div><dt>Quantity</dt><dd>{quantity}</dd></div>}
      {existingGift ? <div><dt>Price per gift</dt><dd>{money(preview.unit_price_before)} → {money(action.unit_price ?? preview.unit_price_before)}</dd></div> :
        'unit_price' in action && <div><dt>Price per gift</dt><dd>{money(action.unit_price)}</dd></div>}
      {'amount' in action && <div><dt>Budget</dt><dd>{money(preview.budget_before)} → {money(action.amount)}</dd></div>}
      {'target' in action && <div><dt>Gift target</dt><dd>{coverage?.target_before ?? 'Not set'} → {action.target}</dd></div>}
      {coverage && !intake && <>
        <div><dt>Ideas</dt><dd>{coverage.ideas_before} → {coverage.ideas_after}</dd></div>
        <div><dt>Bought</dt><dd>{coverage.bought_before} → {coverage.bought_after}</dd></div>
        <div><dt>Still needed</dt><dd>{planning && coverage.target_before == null ? 'Not set' : coverage.remaining_before} → {coverage.remaining_after}</dd></div>
      </>}
    </dl>
  </>;
}

export function GiftingChat({ initialEvent }: { initialEvent?: number }) {
  const { user, token } = useAuth();
  const sameSession = Boolean(token && token === getToken());
  const bindings = usePersonBindings();
  const events = useOccurrences();
  const preview = getRecipientPreview();
  const viewer = bindings.data?.bindings.some(binding =>
    binding.user_id === user?.id && binding.person_id === bindings.data?.viewer_person_id && binding.verified
  ) ? `${user?.id}:${bindings.data?.viewer_person_id}` : null;

  return <div className={styles.page}>
    <header className={styles.heading}>
      <h1>Chat with Confetti</h1>
      <p>Ask who still needs a gift, add a recipient, or tell Confetti what you found.</p>
    </header>
    {preview ? <p role="status">End recipient preview to use chat.</p> :
      bindings.isError || events.isError ? <div role="alert">
        <p>Chat couldn’t load your gift plans.</p>
        <Button type="button" variant="outline" onClick={() => { void bindings.refetch(); void events.refetch(); }}>Try again</Button>
      </div> : token && sameSession && bindings.isFetchedAfterMount && events.data ?
        viewer ? <Conversation key={JSON.stringify([viewer, token, initialEvent])} viewer={viewer} token={token} initialEvent={initialEvent} events={events.data} /> :
          <p>Chat needs a verified person link. <Link href="/people/identity" className={styles.accountLink}>Open account links</Link></p> :
        <p role="status">Loading your gift plans…</p>}
  </div>;
}

function Conversation({ viewer, token, initialEvent, events }: {
  viewer: string;
  token: string;
  initialEvent?: number;
  events: Occurrence[];
}) {
  const [eventId, setEventId] = useState(() => initialEvent ?? readChatEvent(viewer));
  const [turns, setTurns] = useState<{ id: number; message: string; reply: string }[]>([]);
  const [response, setResponse] = useState<ChatReply>();
  const [draft, setDraft] = useState('');
  const [lastReceipt, setReceipt] = useState<{ result: ChatReceipt; description: string; recovered?: boolean }>();
  const [gift, setGift] = useState<{ requestId: string; continuation: string }>();
  const [pending, setPending] = useState<'send' | 'confirm' | 'undo'>();
  const [confirmation, setConfirmation] = useState<ChatConfirmation | null>();
  const [error, setError] = useState('');
  const busy = useRef(false);
  const mounted = useRef(false);
  const reviewHeading = useRef<HTMLElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const replyEnd = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();
  const store = useMemo(() => chatRecovery(viewer, token), [viewer, token]);
  const secureRecovery = globalThis.isSecureContext !== false && Boolean(globalThis.crypto?.subtle);
  const event = events.find(item => item.id === eventId);
  const receipt = lastReceipt?.result.type === 'create_event' || lastReceipt?.result.occurrence_id === event?.id ? lastReceipt : undefined;
  const followup = response?.followup;
  const preview = response?.preview;
  const choosing = Boolean(followup && followup.kind !== 'target' && followup.options.length);
  const locked = confirmation !== null;
  const canContinue = Boolean(gift && receipt?.result.status === 'applied' &&
    gift.requestId === receipt.result.request_id && event?.id === receipt.result.occurrence_id);
  const composerDisabled = Boolean(preview || choosing || locked || canContinue);
  const isCurrent = () => mounted.current && getToken() === token && !getRecipientPreview();

  useEffect(() => {
    let current = true;
    mounted.current = true;
    setConfirmation(undefined);
    setReceipt(undefined);
    const ownsSession = () => current && getToken() === token && !getRecipientPreview();
    void store.load().then(async recovery => {
      if (!ownsSession()) return;
      if (recovery && 'pending' in recovery) {
        setConfirmation(recovery.pending);
        if (recovery.pending.action.type !== 'create_event') setEventId(recovery.pending.action.occurrence_id);
        return;
      }
      if (recovery && 'receiptId' in recovery) {
        try {
          const result = await giftingChatApi.receipt(recovery.receiptId);
          if (ownsSession()) setReceipt({ result, description: actionLabels[result.type], recovered: true });
        } catch (failure) {
          if (ownsSession() && !(failure instanceof ApiError && failure.statusCode === 404)) {
            setError('Reload this tab to check your saved change.');
          }
        }
      }
      if (ownsSession()) setConfirmation(null);
    });
    return () => { current = false; mounted.current = false; };
  }, [store, token]);

  useEffect(() => {
    rememberChatEvent(viewer, event?.id);
  }, [viewer, event?.id]);

  useEffect(() => {
    reviewHeading.current?.focus();
  }, [preview]);

  useEffect(() => {
    if (!preview && (turns.length || receipt || confirmation)) replyEnd.current?.scrollIntoView?.({ block: 'nearest' });
  }, [preview, turns, receipt, confirmation, error]);

  function resetConversation() {
    setTurns([]);
    setResponse(undefined);
    setGift(undefined);
    setDraft('');
    setError('');
  }

  async function run(operation: NonNullable<typeof pending>, work: () => Promise<void>) {
    if (busy.current || !isCurrent()) return;
    busy.current = true;
    setPending(operation);
    setError('');
    try {
      await work();
    } catch (failure) {
      if (!isCurrent()) return;
      if (failure instanceof ApiError && failure.statusCode === 401) {
        setError('Your session ended. Sign in again to continue.');
      } else if (operation === 'send') {
        setError(failure instanceof ApiError && failure.statusCode === 403
          ? failure.message
          : 'Chat couldn’t answer right now. Try again, or start a new conversation.');
      } else if (operation === 'confirm') {
        setError('Confirmation couldn’t be verified. Retry to check or complete the same change.');
      } else {
        setError(failure instanceof ApiError && [403, 409, 410].includes(failure.statusCode)
          ? 'This change can no longer be undone here.'
          : 'Undo couldn’t be verified. Try Undo again.');
      }
    } finally {
      setPending(undefined);
      busy.current = false;
    }
  }

  function send(message: string, option?: NonNullable<ChatReply['followup']>['options'][number]) {
    if (locked || preview || canContinue || (choosing && !option) || (!message && !option)) return;
    if (followup?.kind === 'target' && !option && (!/^\d{1,10}$/.test(message) || Number(message) > 2_147_483_647)) {
      setError('Enter a whole number of gifts, starting at zero.');
      composer.current?.focus();
      return;
    }
    sendTurn({
      message,
      occurrence_id: event?.id,
      continuation: followup?.continuation,
      selection: option?.selection,
    }, option?.label ?? message);
  }

  function sendTurn(input: ChatMessage, label: string) {
    void run('send', async () => {
      const result = await giftingChatApi.message(input);
      if (!isCurrent()) return;
      setTurns(previous => [...previous.slice(-19), { id: (previous.at(-1)?.id ?? 0) + 1, message: label, reply: result.reply }]);
      setGift(undefined);
      setResponse(result);
      setDraft('');
      const selectedEvent = (result.preview && 'occurrence_id' in result.preview.action
        ? result.preview.action.occurrence_id : undefined) ?? input.selection?.occurrence_id;
      if (selectedEvent !== undefined) setEventId(selectedEvent);
    });
  }

  function start(prompt: string) {
    setDraft(prompt);
    composer.current?.focus();
  }

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (draft.length <= 1000) send(draft.trim());
  }

  function confirmChange(change: ChatConfirmation, review?: ChatPreview) {
    void run('confirm', async () => {
      const { request_id, action, preview_token } = change;
      const request = { request_id, action, preview_token };
      if (!confirmation) {
        if (!await store.save({ pending: request }, isCurrent)) {
          if (isCurrent()) setError('Allow site storage to confirm and recover your change after reload.');
          return;
        }
        if (!isCurrent()) return;
        setConfirmation(request);
        const continuation = response?.gift_continuation;
        setGift(continuation ? { requestId: request_id, continuation } : undefined);
      }
      setResponse(undefined);
      setReceipt(undefined);
      let result: ChatReceipt;
      try {
        result = await giftingChatApi.confirm(request);
      } catch (failure) {
        if (isCurrent() && failure instanceof ApiError && (
          (failure.statusCode === 404 && failure.code === 'NOT_FOUND') ||
          (failure.statusCode === 409 && failure.code === 'CONFLICT') ||
          (failure.statusCode === 422 && failure.code === 'VALIDATION_ERROR')
        ) && await store.save(null, isCurrent)) {
          setConfirmation(null);
          setGift(undefined);
          setError(`${failure.message} Ask again for a fresh review.`);
          return;
        }
        throw failure;
      }
      if (!isCurrent()) return;
      const saved = await store.save({ receiptId: result.receipt_id }, isCurrent);
      if (!isCurrent()) return;
      const description = review ? [actionLabels[result.type], review.recipient_name, review.occurrence_name].filter(Boolean).join(' · ') : actionLabels[result.type];
      setReceipt({ result, description, recovered: !review && gift?.requestId !== request_id });
      setConfirmation(null);
      if (!saved) setError('The change was saved. Its confirmation may need to be retried after reload.');
      void invalidateGiftingQueries(queryClient);
    });
  }

  return <section className={styles.panel} aria-label="Gifting conversation">
    <div className={styles.event}>
      <div>
        <label htmlFor="chat-event">Event</label>
        <select id="chat-event" value={event?.id ?? ''} disabled={Boolean(pending || preview || followup || locked)} onChange={e => {
          setEventId(Number(e.target.value) || undefined);
          resetConversation();
        }}>
          <option value="">Choose an event later</option>
          {events.map(item => <option key={item.id} value={item.id}>
            {item.name} · {dateLabel(item.date)}{item.closed ? ' · Closed' : ''}
          </option>)}
        </select>
      </div>
      {event && <Link href={`/events/${event.id}/who`}>Roll call</Link>}
    </div>

    <div className={styles.thread}>
      {turns.length === 0 && !locked && !receipt && <div className={styles.starters}>
        <p>What would you like to do?</p>
        <div className={styles.controls}>
          <Button type="button" variant="outline" disabled={Boolean(pending)} onClick={() => send('Who still needs gifts?')}>Who still needs gifts?</Button>
          <Button type="button" variant="outline" disabled={Boolean(pending)} onClick={() => start('Add recipient ')}>Add a recipient</Button>
          <Button type="button" variant="outline" disabled={Boolean(pending)} onClick={() => start('Save idea ')}>Save a gift idea</Button>
          <Button type="button" variant="outline" disabled={Boolean(pending)} onClick={() => start('I bought ')}>Record a purchase</Button>
        </div>
      </div>}
      <div role="log" aria-label="Conversation messages" aria-relevant="additions" className={styles.messages}>
        {turns.map(turn => <div className={styles.turn} key={turn.id}>
          <p className={styles.sent}><span className="sr-only">You: </span>{turn.message}</p>
          <p className={styles.reply}><span className="sr-only">Confetti: </span>{turn.reply}</p>
        </div>)}
      </div>
      {followup && <div className={styles.followup}>
        {followup.options.length > 0 && <div className={styles.controls} role="group" aria-label="Reply options">
          {followup.options.map(option => <Button key={JSON.stringify(option.selection)} type="button" variant="outline" disabled={Boolean(pending)} onClick={() => send('', option)}>{option.label}</Button>)}
        </div>}
        <Button type="button" variant="ghost" disabled={Boolean(pending)} onClick={() => {
          setResponse(undefined);
          setDraft('');
          setError('');
        }}>Ask something else</Button>
      </div>}
      {preview && <section className={styles.review} aria-labelledby="chat-review" tabIndex={-1} ref={reviewHeading}>
        <Review preview={preview} />
        <div className={styles.controls}>
          <Button type="button" disabled={Boolean(pending || locked || !secureRecovery)} onClick={() => confirmChange(preview, preview)}>Confirm change</Button>
          <Button type="button" variant="outline" disabled={Boolean(pending)} onClick={() => { setResponse(undefined); setError(''); }}>Discard</Button>
        </div>
        {!secureRecovery && <p>Open Confetti over HTTPS to confirm with reload recovery.</p>}
      </section>}
      {confirmation && !receipt && <section className={styles.review} aria-label="Pending confirmation">
        <p>Check the change you confirmed before continuing.</p>
        <Button type="button" disabled={Boolean(pending)} onClick={() => confirmChange(confirmation)}>Retry confirmation</Button>
      </section>}
      {receipt && <section className={styles.receipt} aria-label="Latest change receipt">
        <div role="status">
          <strong>{receipt.result.status === 'undone' ? 'Change undone' : 'Change saved'}</strong>
          <p>{receipt.description}</p>
          {receipt.recovered && receipt.result.status === 'applied' &&
            (receipt.result.type === 'plan_recipient' || receipt.result.type === 'create_recipient') &&
            <p>The target is saved. If you were adding a gift, send the gift message again after reloading.</p>}
        </div>
        {canContinue && gift && <div className={styles.controls}>
          <Button type="button" disabled={Boolean(pending)} onClick={() => sendTurn({
            message: '', occurrence_id: event?.id, continuation: gift.continuation,
          }, 'Continue with gift')}>Continue with gift</Button>
          <Button type="button" variant="outline" disabled={Boolean(pending)} onClick={() => setGift(undefined)}>Cancel gift</Button>
        </div>}
        {receipt.result.type === 'create_event' && receipt.result.status === 'applied' && receipt.result.occurrence_id !== eventId && <Button type="button" variant="outline" disabled={Boolean(pending || preview || followup)} onClick={() => {
          setEventId(receipt.result.occurrence_id);
          resetConversation();
        }}>Switch to created event</Button>}
        {receipt.result.status === 'applied' && <Button type="button" variant="outline" disabled={Boolean(pending || preview || followup)} onClick={() => {
          void run('undo', async () => {
            const result = await giftingChatApi.undo(receipt.result.receipt_id);
            if (!isCurrent()) return;
            setGift(undefined);
            setReceipt({ ...receipt, result });
            void invalidateGiftingQueries(queryClient);
          });
        }}>Undo</Button>}
      </section>}
      {pending && <p role="status">{pending === 'send' ? 'Confetti is working…' : pending === 'confirm' ? 'Confirming change…' : 'Undoing change…'}</p>}
      {error && <p className={styles.error} role="alert">{error}</p>}
      <div ref={replyEnd} />
    </div>

    <form className={styles.composer} onSubmit={submit}>
      <label htmlFor="chat-message">{followup?.kind === 'target' ? 'How many gifts?' : 'Message'}</label>
      <div>
        <textarea id="chat-message" ref={composer} value={draft} onChange={e => setDraft(e.target.value)}
          rows={2} maxLength={1000} inputMode={followup?.kind === 'target' ? 'numeric' : 'text'} disabled={composerDisabled} readOnly={Boolean(pending)}
          placeholder={followup?.kind === 'target' ? 'Enter a number' : choosing ? 'Choose a reply above' : 'I bought a puzzle for Jo for $18'} />
        <div className={styles.composerActions}>
          {!pending && !composerDisabled && followup?.kind !== 'target' &&
            <DictateButton key={event?.id ?? 'no-event'} composer={composer} isCurrent={isCurrent} onInsert={setDraft} onError={setError} />}
          <Button type="submit" disabled={Boolean(pending || composerDisabled || !draft.trim() || draft.length > 1000)}>Send</Button>
        </div>
      </div>
      {draft.length > 1000 && <p role="status">Shorten your message by {draft.length - 1000} characters to send.</p>}
    </form>
  </section>;
}
