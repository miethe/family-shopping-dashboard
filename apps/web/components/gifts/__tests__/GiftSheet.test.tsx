import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { LookupResults, LookupStatus } from '@/lib/api/gift-lookup';
import type { GiftLinkPreview } from '@/lib/api/gift-preview';
import { apiClient } from '@/lib/api/client';
import { GiftPriority, type Gift } from '@/types';
import { AddGiftModal } from '../AddGiftModal';
import { GiftEditModal } from '../GiftEditModal';

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { id: 1 } }) }));
afterEach(() => vi.restoreAllMocks());

const gift: Gift = {
  id: 14, name: 'Crayola light-up tracing pad', status: 'purchased', price: 24.99,
  url: null, image_url: null, source: null, description: null, notes: null, quantity: 1,
  sale_price: null, purchase_date: null, additional_urls: [], priority: GiftPriority.MEDIUM,
  brand_id: 1, brand: { id: 1, name: 'Crayola' }, stores: [{ id: 3, name: 'Target', url: null }],
  person_ids: [2], extra_data: null, from_santa: false, created_at: '', updated_at: '',
};

function mount(component: React.ReactNode, saved: Gift = gift, status: LookupStatus = 'off') {
  const get = vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
    switch (path) {
      case '/gifts/lookup': return { status };
      case '/person-bindings': return { viewer_person_id: 1, bindings: [] };
      case '/persons': return { items: [{ id: 1, display_name: 'Sam' }, { id: 2, display_name: 'Wren' }] };
      case '/gifting/occurrences': return [{ id: 4, name: 'Christmas', date: '2026-12-25' }];
      case '/gifting/occurrences/4/closet':
        return { shelves: [
          { person_id: 1, is_own: true, gifts: [] },
          { person_id: 2, is_own: false, gifts: [
            { id: 20, name: 'Wooden tea set', state: 'wrapped', quantity: 1, price: '24.00' },
          ] },
        ] };
      case '/brands': return { items: [gift.brand] };
      case '/stores': return { items: gift.stores };
      case '/stores/recents':
      case '/brands/recents': return [];
      default: throw new Error(`Unexpected GET ${path}`);
    }
  });
  const post = vi.spyOn(apiClient, 'post').mockResolvedValue(saved);
  const patch = vi.spyOn(apiClient, 'patch').mockResolvedValue(saved);
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    {component}
  </QueryClientProvider>);
  return { get, post, patch, user: userEvent.setup({ delay: null }) };
}

const add = () => <AddGiftModal isOpen onClose={vi.fn()} />;
const edit = () => <GiftEditModal gift={gift} isOpen onClose={vi.fn()} />;
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const fillName = () => fireEvent.change(screen.getByLabelText(/Name \(required\)/), { target: { value: gift.name } });

test('saves from step one without a recipient and keeps a manually typed URL', async () => {
  const { user, post } = mount(add(), { ...gift, status: 'idea', person_ids: [] });
  expect(button('Save idea')).toBeDisabled();
  fillName();
  await user.type(screen.getByLabelText('or paste a link'), 'https://example.test/tracing-pad');
  await user.click(button('Save idea'));
  expect(await screen.findByRole('heading', { name: 'Saved', level: 2 })).toBeVisible();
  expect(post).toHaveBeenCalledExactlyOnceWith('/gifts', expect.objectContaining({
    name: gift.name, url: 'https://example.test/tracing-pad', person_ids: [], status: 'idea',
  }));
  await user.click(button('Add another'));
  expect(screen.getByLabelText(/Name \(required\)/)).toHaveValue('');
});

const shopLink = 'https://cloudcart.example/observatory';
const preview: GiftLinkPreview = {
  status: 'preview', url: shopLink, title: 'Pocket Observatory',
  image_url: 'https://cloudcart.example/observatory.png', price: '24.99',
  price_unsure: false, currency: 'USD', brand_guess: { id: 20, name: 'Little Orbit' },
  store: { id: 21, name: 'Cloud Cart', domain: 'cloudcart.example' },
};

function pasteLink(value = shopLink) {
  const field = screen.getByLabelText<HTMLInputElement>('or paste a link');
  field.setSelectionRange(0, field.value.length);
  fireEvent.paste(field, { clipboardData: { getData: () => value } });
}

test('shows pulled details and only fills the draft after Looks right', async () => {
  const { user, post } = mount(add());
  post.mockResolvedValueOnce(preview);
  pasteLink();
  const card = await screen.findByRole('region', { name: 'Link preview' });
  expect(within(card).getByRole('img', { name: preview.title! })).toHaveAttribute('src', preview.image_url);
  expect(within(card).getByText('$24.99')).toBeVisible();
  expect(within(card).getByText('from cloudcart.example')).toBeVisible();
  expect(screen.getByLabelText('Name (required)')).toHaveValue('');
  expect(post).toHaveBeenCalledExactlyOnceWith('/gifts/preview', { url: shopLink });

  await user.click(button('Looks right'));
  expect(screen.getByLabelText('Name (required)')).toHaveValue(preview.title);
  expect(screen.queryByRole('region', { name: 'Link preview' })).toBeNull();
  await user.click(button('Next'));
  expect(button('Cloud Cart')).toHaveAttribute('aria-pressed', 'true');
  await user.click(button('Next'));
  expect(button('Little Orbit')).toHaveAttribute('aria-pressed', 'true');
  await user.click(button('Save'));
  expect(post).toHaveBeenLastCalledWith('/gifts', expect.objectContaining({
    name: preview.title, url: shopLink, price: 24.99, store_ids: [21], brand_id: 20,
    image_url: preview.image_url,
  }));
}, 15_000);

test('Fix something focuses the name and discards the pulled fields', async () => {
  const { user, post } = mount(add());
  post.mockResolvedValueOnce(preview);
  pasteLink();
  await user.click(await screen.findByRole('button', { name: 'Fix something' }));
  const name = screen.getByLabelText('Name (required)');
  expect(name).toHaveFocus();
  expect(name).toHaveValue('');
  expect(screen.queryByRole('region', { name: 'Link preview' })).toBeNull();
  await user.type(name, 'Observatory kit');
  await user.click(button('Save idea'));
  expect(post).toHaveBeenLastCalledWith('/gifts', expect.objectContaining({
    name: 'Observatory kit', url: shopLink, price: null, store_ids: [], brand_id: null, image_url: null,
  }));
}, 15_000);

test('a refused shop leaves the link and can be saved by hand', async () => {
  const { user, post } = mount(add());
  post.mockResolvedValueOnce({ status: 'shop_refused', url: shopLink, reason: 'http_403' });
  pasteLink();
  expect(await screen.findByText('That shop would not share details. We kept the link.')).toBeVisible();
  expect(screen.getByLabelText('or paste a link')).toHaveValue(shopLink);
  expect(button('Save idea')).toBeDisabled();
  fillName();
  await user.click(button('Save idea'));
  expect(post).toHaveBeenLastCalledWith('/gifts', expect.objectContaining({ name: gift.name, url: shopLink }));
});

test('an approximate price remains a hint and quick save leaves the price empty', async () => {
  const { user, post } = mount(add());
  post.mockResolvedValueOnce({ ...preview, price_unsure: true });
  fillName();
  pasteLink();
  expect(await screen.findByText('about $24.99')).toBeVisible();
  await user.click(button('Looks right'));
  expect(screen.getByLabelText('Name (required)')).toHaveValue(gift.name);
  for (let step = 0; step < 3; step++) await user.click(button('Next'));
  expect(screen.getByText(/The shop showed about/)).toBeVisible();
  expect(screen.getByLabelText('Price')).toHaveValue(null);
  await user.click(button('Save'));
  expect(post).toHaveBeenLastCalledWith('/gifts', expect.objectContaining({ name: gift.name, price: null }));
}, 15_000);

test('ignores the result of a preview for a replaced link', async () => {
  const { post } = mount(add());
  let complete!: (result: GiftLinkPreview) => void;
  post.mockImplementationOnce(() => new Promise((resolve) => { complete = resolve; }));
  post.mockResolvedValueOnce({ status: 'shop_refused', url: 'https://closed.example/', reason: 'http_403' });
  pasteLink();
  pasteLink('https://closed.example/');
  expect(await screen.findByText('That shop would not share details. We kept the link.')).toBeVisible();
  complete(preview);
  expect(screen.queryByRole('region', { name: 'Link preview' })).toBeNull();
});

test('skips all four optional steps and still saves', async () => {
  const { user, post } = mount(add());
  fillName();
  await user.click(button('Next'));
  for (const name of ['What brand?', 'Price and where it stands', 'Picture']) {
    await user.click(button('Skip'));
    expect(screen.getByRole('heading', { name, level: 2 })).toBeVisible();
  }
  expect(screen.queryByText(/Find pictures/i)).toBeNull();
  await user.click(button('Skip'));
  expect(await screen.findByRole('heading', { name: 'Saved', level: 2 })).toBeVisible();
  expect(post).toHaveBeenCalledTimes(1);
});

test('preserves name, recipient, link, store, guessed brand, price, status and holiday across Back', async () => {
  const { user, post } = mount(add());
  fillName();
  await user.click(await screen.findByRole('button', { name: /Wren/ }));
  fireEvent.change(screen.getByLabelText('or paste a link'), { target: { value: 'example.test/pad' } });
  await user.click(button('Next'));
  await user.click(await screen.findByRole('button', { name: 'Target' }));
  await user.click(button('Next'));
  expect(await screen.findByRole('button', { name: 'Crayola from the name' })).toHaveAttribute('aria-pressed', 'true');
  await user.click(button('Next'));
  fireEvent.change(screen.getByLabelText('Price'), { target: { value: '24.99' } });
  await user.click(button('Bought'));
  await user.selectOptions(screen.getByLabelText('Holiday'), '4');
  await user.click(button('Next'));
  await user.click(button('‹ Back'));
  expect(screen.getByLabelText('Price')).toHaveValue(24.99);
  expect(button('Bought')).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByLabelText('Holiday')).toHaveValue('4');
  await user.click(button('‹ Back'));
  await user.click(button('‹ Back'));
  expect(await screen.findByRole('button', { name: 'Target' })).toHaveAttribute('aria-pressed', 'true');
  await user.click(button('‹ Back'));
  expect(screen.getByLabelText(/Name \(required\)/)).toHaveValue(gift.name);
  expect(screen.getByLabelText('or paste a link')).toHaveValue('example.test/pad');
  expect(screen.getByRole('button', { name: /Wren/ })).toHaveAttribute('aria-pressed', 'true');
  await user.click(button('Save'));
  expect(post).toHaveBeenCalledExactlyOnceWith('/gifts', expect.objectContaining({
    person_ids: [2], price: 24.99, status: 'purchased', store_ids: [3], brand_id: 1, occurrence_id: 4,
  }));
}, 15_000);

test('opens each Edit row in the same step, discards Cancel, and saves only the edited fields', async () => {
  const { user, patch } = mount(edit());
  for (const [row, heading] of [
    ['Name and who', 'What is it, and who is it for?'],
    ['Store', 'Where is it from?'],
    ['Brand', 'What brand?'],
    ['Price and status', 'Price and where it stands'],
    ['Picture', 'Picture'],
  ]) {
    await user.click(screen.getByRole('button', { name: new RegExp(`^${row} `) }));
    expect(screen.getByRole('heading', { name: heading, level: 2 })).toBeVisible();
    if (row === 'Store') await user.click(await screen.findByRole('button', { name: 'Target' }));
    await user.click(button('Cancel'));
  }
  expect(patch).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: /^Store Target/ }));
  expect(await screen.findByRole('button', { name: 'Target' })).toHaveAttribute('aria-pressed', 'true');
  await user.click(button('Target'));
  await user.click(button('Done'));
  expect(patch).toHaveBeenCalledExactlyOnceWith('/gifts/14', { store_ids: [] });
});

test('More details exposes every legacy extra and saves notes and purchaser', async () => {
  const { user, patch } = mount(edit());
  await user.click(button('More details'));
  const labels = Array.from(document.querySelectorAll('#gift-more-details label, #gift-more-details summary'),
    (element) => element.textContent?.trim()).filter(Boolean);
  expect(labels).toEqual([
    'Notes', 'Quantity*', 'Sale price', 'Purchase date', 'Extra links', 'More stores', 'Other',
    'Description', 'PriorityLowMediumHigh', 'PurchaserUnassignedSamWren', 'Source',
  ]);
  await user.type(screen.getByLabelText('Notes'), 'On the top shelf');
  await user.selectOptions(screen.getByLabelText('Purchaser'), '1');
  await user.click(button('Done'));
  expect(patch).toHaveBeenCalledExactlyOnceWith('/gifts/14', { notes: 'On the top shelf', purchaser_id: 1 });
});

test('does not offer the viewer as recipient or render their own shelf in Saved', async () => {
  const { user, get } = mount(add(), { ...gift, holiday_placement_ids: [21] });
  fillName();
  await user.click(await screen.findByRole('button', { name: /Wren/ }));
  expect(screen.queryByRole('button', { name: /Sam/ })).toBeNull();
  await user.click(button('Next'));
  for (let i = 0; i < 2; i++) await user.click(button('Skip'));
  await user.selectOptions(screen.getByLabelText('Holiday'), '4');
  await user.click(button('Save'));
  const shelf = await screen.findByRole('region', { name: 'Wren’s shelf' });
  expect(await within(shelf).findByText('Wooden tea set')).toBeVisible();
  expect(screen.queryByRole('region', { name: /Sam/ })).toBeNull();
  expect(get).toHaveBeenCalledWith('/gifting/occurrences/4/closet');
});

const lookupResults: LookupResults = {
  status: 'results', pictures: ['https://photos.example.test/pad.png'],
  seen_at: [
    { store: { id: 4, name: 'Cloud Cart' }, price: '18.50', price_unsure: false,
      currency: 'USD', url: 'https://cloudcart.example.test/pad' },
  ],
  looked_up_at: '2026-12-01T12:00:00Z',
};

async function goToPicture(user: ReturnType<typeof userEvent.setup>) {
  for (let index = 0; index < 4; index += 1) await user.click(button('Next'));
  expect(screen.getByRole('heading', { name: 'Picture', level: 2 })).toBeVisible();
}

test('offers lookup after saving and only patches picked results', async () => {
  const { user, post, patch } = mount(add(), gift, 'available');
  post.mockResolvedValueOnce(gift).mockResolvedValueOnce(lookupResults);
  fillName();
  await user.click(button('Save idea'));
  expect(await screen.findByRole('button', { name: 'Find pictures and prices for this' })).toBeVisible();
  expect(post).toHaveBeenCalledTimes(1);
  await user.click(button('Find pictures and prices for this'));
  expect(await screen.findByRole('region', { name: 'Pictures' })).toBeVisible();
  expect(post).toHaveBeenLastCalledWith('/gifts/14/lookup');
  expect(patch).not.toHaveBeenCalled();

  await user.click(button('Use picture 1'));
  expect(patch).toHaveBeenCalledExactlyOnceWith('/gifts/14', { image_url: lookupResults.pictures[0] });
  await user.click(button('Use price and store'));
  expect(patch).toHaveBeenLastCalledWith('/gifts/14', { price: 18.5, store_ids: [3, 4] });
});

test('picture lookup works on a draft and only saves the picked image with the gift', async () => {
  const { user, post, patch } = mount(add(), gift, 'available');
  post.mockResolvedValueOnce(lookupResults).mockResolvedValueOnce(lookupResults).mockResolvedValueOnce(gift);
  fillName();
  await goToPicture(user);
  expect(post).not.toHaveBeenCalled();
  await user.click(button('Find pictures'));
  await user.click(await screen.findByRole('button', { name: 'None of these' }));
  expect(screen.queryByRole('img', { name: gift.name })).toBeNull();
  await user.click(button('Find pictures'));
  await user.click(await screen.findByRole('button', { name: 'Use picture 1' }));
  await user.click(button('None of these'));
  expect(screen.getByRole('img', { name: gift.name })).toHaveAttribute('src', lookupResults.pictures[0]);
  expect(patch).not.toHaveBeenCalled();
  await user.click(button('Save'));
  expect(post).toHaveBeenLastCalledWith('/gifts', expect.objectContaining({ image_url: lookupResults.pictures[0] }));
});

test('Edit opens the Premium explanation without a search or gift write', async () => {
  const { user, post, patch } = mount(edit(), gift, 'premium_required');
  await user.click(await screen.findByRole('button', { name: /Find pictures and prices.*Premium/ }));
  expect(screen.getByText('Choose what to keep.')).toBeVisible();
  expect(screen.queryByText(/\$24.99/)).toBeNull();
  expect(post).not.toHaveBeenCalled();
  expect(patch).not.toHaveBeenCalled();
  await user.click(button('Not now'));
  expect(screen.getByRole('heading', { name: 'Edit', level: 2 })).toBeVisible();
});

test('Edit closes empty lookup without changing the gift', async () => {
  const { user, post, patch } = mount(edit(), gift, 'available');
  post.mockResolvedValueOnce({ ...lookupResults, pictures: [], seen_at: [] });
  await user.click(await screen.findByRole('button', { name: 'Find pictures and prices' }));
  expect(await screen.findByText('Nothing good found.')).toBeVisible();
  expect(screen.getByText('Looked up', { exact: false })).toBeVisible();
  await user.click(button('None of these'));
  expect(patch).not.toHaveBeenCalled();
  expect(screen.getByRole('heading', { name: 'Edit', level: 2 })).toBeVisible();
});

test('off hides offers in Add Picture and Saved', async () => {
  const { get, user } = mount(add());
  fillName();
  await goToPicture(user);
  expect(get).toHaveBeenCalledWith('/gifts/lookup');
  expect(screen.queryByRole('button', { name: 'Find pictures' })).toBeNull();
  await user.click(button('Save'));
  await screen.findByRole('heading', { name: 'Saved', level: 2 });
  expect(screen.queryByRole('button', { name: 'Find pictures and prices for this' })).toBeNull();
});

test('off hides the Edit offer and its Picture offer', async () => {
  const { get, user } = mount(edit());
  expect(get).toHaveBeenCalledWith('/gifts/lookup');
  expect(screen.queryByRole('button', { name: 'Find pictures and prices' })).toBeNull();
  await user.click(button(/^Picture/));
  expect(screen.queryByRole('button', { name: 'Find pictures' })).toBeNull();
});


test('Edit only creates and applies a new store after Use price and store', async () => {
  const { user, post, patch } = mount(edit(), gift, 'available');
  const store = { id: 5, name: 'new-shop.example.test' };
  post.mockResolvedValueOnce({
    ...lookupResults, seen_at: [{ ...lookupResults.seen_at[0], store: store.name }],
  }).mockResolvedValueOnce(store);
  await user.click(await screen.findByRole('button', { name: 'Find pictures and prices' }));
  const choose = await screen.findByRole('button', { name: 'Use price and store' });
  expect(post).toHaveBeenCalledExactlyOnceWith('/gifts/14/lookup');
  expect(patch).not.toHaveBeenCalled();
  await user.click(choose);
  expect(post).toHaveBeenLastCalledWith('/stores', { name: store.name });
  expect(patch).toHaveBeenCalledExactlyOnceWith('/gifts/14', { price: 18.5, store_ids: [3, 5] });
});
