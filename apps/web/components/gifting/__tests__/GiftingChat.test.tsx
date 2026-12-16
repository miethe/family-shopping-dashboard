import { webcrypto } from 'node:crypto';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ChatMessage, ChatPreview, ChatReply } from '@/lib/api/gifting-chat';
import { clearToken, storeToken } from '@/lib/auth/storage';
import { GiftingChat } from '../GiftingChat';

const auth = vi.hoisted(() => ({ user: { id: 5 }, token: 'synthetic-token' }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => auth }));

const occurrence = { id: 42, name: 'Winter gathering', date: '2026-12-25', closed: false };
const other = { id: 43, name: 'Winter birthday', date: '2026-12-27', closed: false };
const events = [occurrence, other];
const messagePath = '/api/v1/gifting/chat/message';
const confirmPath = '/api/v1/gifting/actions/confirm';
const receiptPath = '/api/v1/gifting/actions/receipts/test-receipt';
const undoPath = `${receiptPath}/undo`;

const reviewFields = {
  request_id: 'test-request',
  preview_token: 'test-preview',
  expires_at: '2099-01-01T00:00:00Z',
  occurrence_name: occurrence.name,
  occurrence_date: occurrence.date,
  recipient_name: 'Robin Sample',
  budget_before: null, gift_name: null, gift_quantity: null, unit_price_before: null,
};
const gap = { target: 2, bought_before: 0, bought_after: 0, ideas_before: 0, ideas_after: 0, remaining_before: 2, remaining_after: 2 };
const add: ChatPreview = {
  ...reviewFields,
  action: { type: 'plan_recipient', occurrence_id: 42, person_id: 9, target: 2 },
  phase: null,
  coverage: { ...gap, target_before: null },
};
const purchase: ChatPreview = {
  ...reviewFields,
  action: { type: 'record_purchase', occurrence_id: 42, person_id: 9, name: 'Puzzle', quantity: 1, unit_price: '18.00', currency: 'USD' },
  phase: 'bought',
  coverage: { ...gap, bought_after: 1, remaining_after: 1 },
};
const idea: ChatPreview = {
  ...purchase,
  action: { type: 'save_idea', occurrence_id: 42, person_id: 9, name: 'Kite', quantity: 1, unit_price: null, currency: 'USD' },
  phase: 'considering',
  coverage: { ...gap, ideas_after: 1 },
};
const receipt = { receipt_id: 'test-receipt', request_id: 'test-request', occurrence_id: 42, person_id: 9, status: 'applied' };
const respond = (reply: string, preview: ChatPreview | null = null, followup: ChatReply['followup'] = null): ChatReply => ({ reply, preview, followup });
const actionBody = ({ action, preview_token, request_id }: ChatPreview) => ({ action, preview_token, request_id });

interface ApiCall { path: string; method: string; body: ChatMessage | undefined; authorization: string | null }
let calls: ApiCall[];
let replyToPost: (call: ApiCall) => object | Response;
const button = (name: string) => screen.getByRole('button', { name });

function mockDictation() {
  const replies: ((text: string | null) => void)[] = [];
  const compose = vi.fn((_id: string) => new Promise<string | null>(resolve => { replies.push(resolve); }));
  const cancel = vi.fn<(id: string) => void>();
  vi.stubGlobal('confettiDictation', { compose, cancel });
  return { compose, cancel, replies };
}

function mount(initialEvent?: number) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = () => <QueryClientProvider client={client}><GiftingChat initialEvent={initialEvent} /></QueryClientProvider>;
  return { ...render(view()), view };
}

async function send(user: ReturnType<typeof userEvent.setup>, text: string, label = 'Message') {
  await user.type(await screen.findByLabelText(label), text);
  await user.click(button('Send'));
}

beforeEach(() => {
  auth.user = { id: 5 };
  auth.token = 'synthetic-token';
  vi.stubGlobal('crypto', webcrypto);
  storeToken('synthetic-token', 600);
  calls = [];
  replyToPost = () => { throw new Error('Unexpected POST'); };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const call = {
      path: new URL(url).pathname,
      method: init.method ?? 'GET',
      body: init.body ? JSON.parse(String(init.body)) : undefined,
      authorization: new Headers(init.headers).get('Authorization'),
    };
    calls.push(call);
    if (call.path.endsWith('/person-bindings')) return Response.json({
      viewer_person_id: 9, bindings: [{ user_id: auth.user.id, person_id: 9, verified: true }],
    });
    if (call.path.endsWith('/occurrences')) return Response.json(events);
    const result = replyToPost(call);
    return result instanceof Response ? result : Response.json(result);
  }));
});

afterEach(() => {
  clearToken();
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

describe('signed-in gifting chat', () => {
  it('inserts dictated text at the selection and waits for Send', async () => {
    const { compose, replies } = mockDictation();
    const user = userEvent.setup();
    mount(42);
    const microphone = await screen.findByRole('button', { name: 'Dictate message' });
    const field = await screen.findByRole('textbox', { name: 'Message' }) as HTMLTextAreaElement;
    await user.type(field, 'I bought something for Jo');
    expect(field).toHaveValue('I bought something for Jo');
    field.setSelectionRange(9, 18);
    await user.click(microphone);
    await act(async () => replies[0]('a “puzzle”'));
    await waitFor(() => expect(field).toHaveValue('I bought a “puzzle” for Jo'));
    expect(compose).toHaveBeenCalledWith(expect.stringMatching(/^[a-f\d-]{36}$/));
    expect(calls.filter(call => call.method === 'POST')).toHaveLength(0);
    replyToPost = () => respond('Received');
    await user.click(button('Send'));
    expect(calls.find(call => call.path === messagePath)?.body?.message).toBe('I bought a “puzzle” for Jo');
  });

  it('cancels only the outgoing compose request when changing events', async () => {
    const { compose, cancel, replies } = mockDictation();
    const user = userEvent.setup();
    mount(42);
    await user.click(await screen.findByRole('button', { name: 'Dictate message' }));
    await user.selectOptions(screen.getByLabelText('Event'), '43');
    expect(cancel).toHaveBeenCalledExactlyOnceWith(compose.mock.calls[0][0]);
    await user.click(button('Dictate message'));
    expect(compose.mock.calls[1][0]).not.toBe(compose.mock.calls[0][0]);
    await act(async () => replies[0]('a private draft'));
    expect(button('Dictate message')).toBeDisabled();
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('');
    await act(async () => replies[1]('a current draft'));
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('a current draft');
    expect(calls.filter(call => call.method === 'POST')).toHaveLength(0);
  });

  it('cancels the old composer at account replacement and protects the next draft', async () => {
    const { compose, cancel, replies } = mockDictation();
    const user = userEvent.setup();
    const view = mount(42);
    await user.type(await screen.findByRole('textbox', { name: 'Message' }), 'Private typed draft');
    await user.click(button('Dictate message'));

    auth.user = { id: 6 };
    auth.token = 'next-account-token';
    storeToken(auth.token, 600);
    view.rerender(view.view());
    expect(cancel).toHaveBeenCalledExactlyOnceWith(compose.mock.calls[0][0]);

    const field = await screen.findByRole('textbox', { name: 'Message' });
    await user.type(field, 'New account draft');
    await act(async () => replies[0]('Private transcript'));
    expect(field).toHaveValue('New account draft');
    expect(calls.filter(call => call.method === 'POST')).toHaveLength(0);
  });

  it('rejects a transcript after the credential expires before React cleanup', async () => {
    const { replies } = mockDictation();
    const user = userEvent.setup();
    mount(42);
    const field = await screen.findByRole('textbox', { name: 'Message' });
    await user.type(field, 'Typed draft');
    await user.click(button('Dictate message'));
    localStorage.setItem('auth_token_expiry', '1');
    await act(async () => replies[0]('Expired transcript'));
    expect(field).toHaveValue('Typed draft');
    expect(calls.filter(call => call.method === 'POST')).toHaveLength(0);
  });

  it('cancels a pending compose when chat unmounts', async () => {
    const { compose, cancel, replies } = mockDictation();
    const user = userEvent.setup();
    const view = mount(42);
    await user.click(await screen.findByRole('button', { name: 'Dictate message' }));
    view.unmount();
    expect(cancel).toHaveBeenCalledExactlyOnceWith(compose.mock.calls[0][0]);
    await act(async () => replies[0]('Discarded transcript'));
    expect(calls.filter(call => call.method === 'POST')).toHaveLength(0);
  });

  it('keeps the typed draft after cancelling and hides the mic in ordinary browsers', async () => {
    const view = mount(42);
    await screen.findByRole('button', { name: 'Who still needs gifts?' });
    expect(screen.queryByRole('button', { name: 'Dictate message' })).toBeNull();
    view.unmount();
    const { replies } = mockDictation();
    const user = userEvent.setup();
    mount(42);
    const field = await screen.findByRole('textbox', { name: 'Message' });
    await user.type(field, 'Keep this');
    await user.click(await screen.findByRole('button', { name: 'Dictate message' }));
    await act(async () => replies[0](null));
    expect(field).toHaveValue('Keep this');
    expect(calls.filter(call => call.method === 'POST')).toHaveLength(0);
  });

  function mockFirstGift(gift: ChatPreview) {
    if (gift.action.type !== 'save_idea' && gift.action.type !== 'record_purchase') throw new Error('Expected gift');
    const plan: ChatPreview = {
      ...add,
      action: { type: 'create_recipient', occurrence_id: 42, name: 'Robin Sample', target: 2 },
    };
    const giftPreview = { ...gift, request_id: 'gift-request' };
    const saved = { ...receipt, type: plan.action.type, gift_id: null, placement_id: null };
    replyToPost = ({ path, body }) => {
      if (path === undoPath) return { ...saved, status: 'undone' };
      if (path === receiptPath) return saved;
      if (path === confirmPath) return body && 'request_id' in body && body.request_id === 'gift-request'
        ? { ...receipt, request_id: 'gift-request', type: gift.action.type, gift_id: 3, placement_id: 4 }
        : saved;
      if (body?.message === 'Who still needs gifts?') return respond('No gift targets are set for this event yet. Try “Plan gifts for [name]”.');
      if (body?.continuation === 'gift') return respond('Review the gift.', giftPreview);
      if (body?.continuation === 'target') return { ...respond('Review the target.', plan), gift_continuation: 'gift' };
      if (body?.continuation === 'create') return respond('How many gifts?', null, { kind: 'target', continuation: 'target', options: [] });
      return respond('Add Robin Sample?', null, { kind: 'create_recipient', continuation: 'create', options: [
        { label: 'Add Robin Sample', selection: { create: true } },
      ] });
    };
    return { plan, giftPreview };
  }

  async function confirmFirstTarget(user: ReturnType<typeof userEvent.setup>, prompt: string) {
    await send(user, prompt);
    await user.click(await screen.findByRole('button', { name: 'Add Robin Sample' }));
    await send(user, '2', 'How many gifts?');
    const review = await screen.findByRole('region', { name: 'Review change' });
    expect(review).toHaveTextContent('Gift targetNot set → 2');
    expect(screen.queryByRole('button', { name: 'Continue with gift' })).toBeNull();
    await user.click(within(review).getByRole('button', { name: 'Confirm change' }));
    return screen.findByRole('button', { name: 'Continue with gift' });
  }

  it.each([
    ['I bought a puzzle for Robin for $18', purchase, 'Price per gift$18.00'],
    ['Save idea kite for Robin', idea, 'GiftKite'],
  ] as const)('continues from an approved target to a separate gift review for %s', async (prompt, gift, detail) => {
    const { plan, giftPreview } = mockFirstGift(gift);
    const user = userEvent.setup();
    mount(42);
    await user.click(await screen.findByRole('button', { name: 'Who still needs gifts?' }));
    expect(await screen.findByText(/No gift targets are set/)).toHaveTextContent('Plan gifts for [name]');
    const next = await confirmFirstTarget(user, prompt);
    expect(calls.filter(call => call.path === confirmPath).map(call => call.body)).toEqual([actionBody(plan)]);
    await user.click(next);
    expect(await screen.findByRole('region', { name: 'Review change' })).toHaveTextContent(detail);
    expect(calls.filter(call => call.path === messagePath).at(-1)?.body).toEqual({
      message: '', occurrence_id: 42, continuation: 'gift',
    });
    expect(calls.filter(call => call.path === confirmPath)).toHaveLength(1);
    await user.click(button('Confirm change'));
    expect(await screen.findByText('Change saved')).toBeVisible();
    expect(calls.filter(call => call.path === confirmPath).map(call => call.body)).toEqual([actionBody(plan), actionBody(giftPreview)]);
  });

  it.each(['cancel', 'undo', 'event', 'account', 'reload'])('clears the pending gift on %s', async (exit) => {
    mockFirstGift(purchase);
    const user = userEvent.setup();
    const owner = mount(42);
    await confirmFirstTarget(user, 'I bought a puzzle for Robin for $18');
    if (exit === 'cancel') await user.click(button('Cancel gift'));
    if (exit === 'undo') {
      await user.click(button('Undo'));
      expect(await screen.findByText('Change undone')).toBeVisible();
    }
    if (exit === 'event') {
      await user.selectOptions(screen.getByLabelText('Event'), '43');
      expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
      expect(screen.queryByRole('region', { name: 'Latest change receipt' })).toBeNull();
      owner.unmount();
      mount(43);
      await waitFor(() => expect(screen.getByLabelText('Message')).toBeEnabled());
      expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
      await user.selectOptions(screen.getByLabelText('Event'), '42');
      expect(button('Undo')).toBeEnabled();
    }
    if (exit === 'reload') {
      owner.unmount();
      mount(42);
      expect(await screen.findByText(/send the gift message again after reloading/)).toBeVisible();
      expect(button('Undo')).toBeEnabled();
    }
    if (exit === 'account') {
      auth.user = { id: 6 };
      auth.token = 'other-synthetic-token';
      storeToken(auth.token, 600);
      owner.rerender(owner.view());
      await waitFor(() => expect(screen.getByLabelText('Message')).toBeEnabled());
    }
    expect(screen.queryByRole('button', { name: 'Continue with gift' })).toBeNull();
    expect(calls.filter(call => call.path === confirmPath)).toHaveLength(1);
    expect(calls.some(call => call.body?.continuation === 'gift')).toBe(false);
  });

  it('resolves event and recipient, then asks for an explicit target before previewing any change', async () => {
    replyToPost = ({ path, body }) => {
      if (path === confirmPath) return { ...receipt, type: 'plan_recipient', gift_id: null, placement_id: null };
      if (body?.continuation === 'target') return respond('Here is the plan.', add);
      if (body?.continuation === 'recipient') return respond('How many gifts should Robin need?', null, { kind: 'target', continuation: 'target', options: [] });
      if (body?.continuation === 'occurrence') return respond('Which Robin?', null, { kind: 'recipient', continuation: 'recipient', options: [
        { label: 'Robin Sample', selection: { person_id: 9 } },
        { label: 'Robin Example', selection: { person_id: 10 } },
      ] });
      return respond('Which event?', null, { kind: 'occurrence', continuation: 'occurrence', options: events.map(event => ({ label: event.name, selection: { occurrence_id: event.id } })) });
    };
    const user = userEvent.setup();
    mount();
    await send(user, 'We need gifts for Robin');
    await user.click(await screen.findByRole('button', { name: 'Winter gathering' }));
    await user.click(await screen.findByRole('button', { name: 'Robin Sample' }));
    expect(screen.queryByRole('button', { name: 'Confirm change' })).toBeNull();
    expect(calls.filter(call => call.path === confirmPath)).toHaveLength(0);
    await send(user, '2', 'How many gifts?');
    const review = await screen.findByRole('region', { name: 'Review change' });
    expect(review).toHaveFocus();
    expect(review).toHaveTextContent('Robin Sample · Winter gathering');
    expect(review).toHaveTextContent('Gift targetNot set → 2');
    expect(calls.filter(call => call.path === messagePath).map(call => call.body)).toEqual([
      { message: 'We need gifts for Robin' },
      { message: '', continuation: 'occurrence', selection: { occurrence_id: 42 } },
      { message: '', occurrence_id: 42, continuation: 'recipient', selection: { person_id: 9 } },
      { message: '2', occurrence_id: 42, continuation: 'target' },
    ]);
    expect(calls.filter(call => call.path === confirmPath)).toHaveLength(0);
    await user.click(within(review).getByRole('button', { name: 'Confirm change' }));
    expect(await screen.findByText('Change saved')).toBeVisible();
    expect(calls.find(call => call.path === confirmPath)).toMatchObject({ body: actionBody(add), authorization: 'Bearer synthetic-token' });
  });

  it('discards ideas and recovers a committed purchase and its Undo across reloads', async () => {
    let attempts = 0;
    let committed = false;
    const applied = { ...receipt, type: 'record_purchase', gift_id: 3, placement_id: 4 };
    replyToPost = ({ path, body }) => {
      if (path === undoPath) return { ...receipt, type: 'record_purchase', status: 'undone', gift_id: 3, placement_id: 4 };
      if (path === receiptPath) {
        expect(committed).toBe(true);
        return applied;
      }
      if (path === confirmPath) {
        if (++attempts === 1) {
          committed = true;
          expect(sessionStorage.getItem('confetti-chat-recovery-v1')).toBeTruthy();
          expect(sessionStorage.getItem('confetti-chat-recovery-v1')).not.toContain('Puzzle');
          throw new TypeError('Synthetic lost response');
        }
        if (attempts === 2) return Response.json({
          error: { code: 'GIFTING_ACTION_RETRYABLE', message: 'Synthetic lock timeout' },
        }, { status: 409 });
        return applied;
      }
      return body?.message.startsWith('Save idea') ? respond('Review the idea.', idea) : respond('Review the purchase.', purchase);
    };
    const user = userEvent.setup();
    const initial = mount(42);
    await send(user, 'Save idea kite for Robin');
    expect(await screen.findByRole('region', { name: 'Review change' })).toHaveTextContent('Still needed2 → 2');
    await user.click(button('Discard'));
    expect(calls.some(call => call.path === confirmPath)).toBe(false);
    await send(user, 'Bought a puzzle for Robin for $18');
    const review = await screen.findByRole('region', { name: 'Review change' });
    expect(review).toHaveTextContent('Price per gift$18.00');
    expect(review).toHaveTextContent('Still needed2 → 1');
    await user.click(button('Confirm change'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Confirmation couldn’t be verified');
    initial.unmount();
    const reloaded = mount();
    const retry = await screen.findByRole('button', { name: 'Retry confirmation' });
    expect(screen.getByLabelText('Message')).toBeDisabled();
    expect(attempts).toBe(1);
    await user.click(retry);
    expect(await screen.findByRole('alert')).toHaveTextContent('Confirmation couldn’t be verified');
    await user.click(retry);
    expect(await screen.findByText('Change saved')).toBeVisible();
    expect(calls.filter(call => call.path === confirmPath).map(call => call.body)).toEqual(Array(3).fill(actionBody(purchase)));
    reloaded.unmount();
    mount();
    await user.click(await screen.findByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Change undone')).toBeVisible();
    expect(calls.find(call => call.path === undoPath)).toMatchObject({ method: 'POST', authorization: 'Bearer synthetic-token' });
  });

  it('keeps pending changes private across accounts and blocks writes when storage fails', async () => {
    replyToPost = ({ path }) => {
      if (path === confirmPath) throw new TypeError('Synthetic lost response');
      return respond('Review the purchase.', purchase);
    };
    const user = userEvent.setup();
    const owner = mount(42);
    await send(user, 'Bought a puzzle for Robin for $18');
    await screen.findByRole('region', { name: 'Review change' });
    const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementationOnce(() => { throw new Error('Storage disabled'); });
    await user.click(button('Confirm change'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Allow site storage');
    expect(calls.filter(call => call.path === confirmPath)).toHaveLength(0);
    storage.mockRestore();
    await user.click(button('Confirm change'));
    expect(await screen.findByRole('button', { name: 'Retry confirmation' })).toBeVisible();
    owner.unmount();
    auth.user = { id: 6 };
    auth.token = 'second-synthetic-token';
    storeToken('second-synthetic-token', 600);
    mount();
    await waitFor(() => expect(screen.getByLabelText('Message')).toBeEnabled());
    expect(screen.queryByRole('button', { name: 'Retry confirmation' })).toBeNull();
    expect(calls.filter(call => call.path === confirmPath)).toHaveLength(1);
  });

  it('resumes only the event in the same viewer’s tab and recovers from an unavailable lane', async () => {
    let unavailable = true;
    replyToPost = () => unavailable ? Response.json({ detail: 'Unavailable' }, { status: 503 }) : respond('Robin Sample still needs two gifts.');
    const user = userEvent.setup();
    const first = mount();
    await user.selectOptions(await screen.findByLabelText('Event'), '43');
    await send(user, 'Who needs gifts?');
    expect(await screen.findByRole('alert')).toHaveTextContent('Chat couldn’t answer');
    expect(screen.getByLabelText('Message')).toHaveValue('Who needs gifts?');
    unavailable = false;
    await user.click(button('Send'));
    expect(await screen.findByRole('log')).toHaveTextContent('Robin Sample still needs two gifts.');
    expect(calls.filter(call => call.path === messagePath).at(-1)).toMatchObject({ body: { occurrence_id: 43 }, authorization: 'Bearer synthetic-token' });
    first.unmount();
    const sameViewer = mount();
    expect(await screen.findByLabelText('Event')).toHaveValue('43');
    expect(screen.getByRole('log')).not.toHaveTextContent('Robin Sample');
    auth.user = { id: 6 };
    sameViewer.rerender(sameViewer.view());
    await waitFor(() => expect(screen.getByLabelText('Event')).toHaveValue(''));
    await user.selectOptions(screen.getByLabelText('Event'), '42');
    expect(sessionStorage.getItem('confetti-chat-event')).toBe('6:9/42');
    clearToken();
    expect(sessionStorage.getItem('confetti-chat-event')).toBeNull();
  });
  it('hides the old conversation during an account switch in another tab', async () => {
    const first = mount(42);
    await screen.findByLabelText('Message');
    const before = calls.filter(call => call.method === 'POST').length;
    storeToken('another-signed-in-user', 600);
    first.rerender(first.view());
    expect(screen.queryByLabelText('Message')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', {name: 'Confirm change'})).not.toBeInTheDocument();
    expect(calls.filter(call => call.method === 'POST')).toHaveLength(before);
  });

});

const eventPreview: ChatPreview = {
  ...add, occurrence_name: 'Synthetic Santa', occurrence_date: '2027-12-20', recipient_name: '',
  action: { type: 'create_event', name: 'Synthetic Santa', date: '2027-12-20', occasion_type: 'other' },
};
const groupPreview: ChatPreview = {
  ...add, action: { type: 'add_to_group', occurrence_id: 42, person_id: 9, group_name: 'Teachers' },
  group_is_new: true,
};
const interestsPreview: ChatPreview = {
  ...add, action: { type: 'add_interests', occurrence_id: 42, person_id: 9, interests: ['puzzles', 'PUZZLES', 'tea'] },
  interests_added: ['puzzles', 'tea'],
};

it.each([
  { preview: eventPreview, phrase: 'Add event Synthetic Santa on December 20', detail: 'EventSynthetic SantaDateDec 20, 2027' },
  { preview: groupPreview, phrase: 'Put Robin Sample in Teachers', detail: 'Teachers · New group' },
  { preview: interestsPreview, phrase: 'Robin Sample likes puzzles and tea', detail: 'puzzles, tea' },
])('reviews, confirms and undoes $preview.action.type', async ({ preview, phrase, detail }) => {
  const result = { ...receipt, type: preview.action.type, occurrence_id: preview.action.type === 'create_event' ? 99 : 42, gift_id: null, placement_id: null };
  replyToPost = ({ path }) => {
    if (path === messagePath) return respond('Review this change.', preview);
    if (path === confirmPath || path === receiptPath) return result;
    if (path === undoPath) return { ...result, status: 'undone' };
    throw new Error(`Unexpected path: ${path}`);
  };
  const user = userEvent.setup();
  mount(preview.action.type === 'create_event' ? undefined : 42);
  await send(user, phrase);
  const review = await screen.findByRole('region', { name: 'Review change' });
  expect(review).toHaveTextContent(detail);
  expect(within(review).queryByText('Still needed')).toBeNull();
  expect(calls.filter(call => call.path === confirmPath)).toHaveLength(0);
  await user.click(button('Confirm change'));
  expect(await screen.findByText('Change saved')).toBeVisible();
  if (preview.action.type === 'create_event') {
    expect(review).not.toHaveTextContent('·');
    expect(screen.getByText('Create event · Synthetic Santa')).toBeVisible();
    expect(button('Switch to created event')).toBeEnabled();
  }
  expect(calls.find(call => call.path === confirmPath)?.body).toEqual(actionBody(preview));
  await user.click(button('Undo'));
  expect(await screen.findByText('Change undone')).toBeVisible();
});

it('renders an existing group without claiming to create it', async () => {
  replyToPost = () => respond('Review.', { ...groupPreview, group_is_new: false });
  const user = userEvent.setup();
  mount(42);
  await send(user, 'Add Robin Sample to group Teachers');
  expect(await screen.findByText('Teachers · Existing group')).toBeVisible();
});

it('shows the instance setting refusal plainly', async () => {
  replyToPost = () => Response.json({ error: { code: 'FORBIDDEN', message: 'In-app chat is disabled. Use your paired connector with your own agent subscription.' } }, { status: 403 });
  const user = userEvent.setup();
  mount(42);
  await send(user, 'Who still needs gifts?');
  expect(await screen.findByRole('alert')).toHaveTextContent('In-app chat is disabled. Use your paired connector');
  expect(calls.filter(call => call.path === confirmPath)).toHaveLength(0);
});
