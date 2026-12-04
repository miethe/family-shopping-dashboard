'use client';

import { useRef, useState, type FormEvent } from 'react';
import { UrlListInput } from '@/components/common/UrlListInput';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { useUpdateGift } from '@/hooks/useGift';
import { useCatalogDirectory } from '@/hooks/useCatalog';
import { usePersons } from '@/hooks/usePersons';
import { GiftPriority, type Gift, type GiftUpdate } from '@/types';
import { CatalogPicker } from './CatalogPicker';
import {
  GiftSheet, GiftStep, giftDraft, giftPrice, normalizedGiftLink, priceStatus, steps, useGiftRecipients,
} from './GiftSheet';
import { GiftLookup, LookupButton, useGiftLookup } from './GiftLookup';
import lookupStyles from './gift-lookup.module.css';
import styles from './gift-sheet.module.css';

export interface GiftEditModalProps {
  gift: Gift;
  isOpen: boolean;
  onClose: () => void;
  onSuccess?: () => void;
}

function MoreDetails({ gift, save, busy, onBusyChange, onError }: {
  gift: Gift;
  save: (changes: GiftUpdate) => void;
  busy: boolean;
  onBusyChange: (busy: boolean) => void;
  onError: (message: string) => void;
}) {
  const [urls, setUrls] = useState(gift.additional_urls ?? []);
  const [stores, setStores] = useState(gift.stores?.map((store) => store.id) ?? []);
  const { data: people } = usePersons({ limit: 100 });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const optional = (name: string) => String(data.get(name) ?? '').trim() || null;
    let salePrice: number | null;
    try {
      salePrice = giftPrice(String(data.get('sale_price') ?? ''));
    } catch (error) {
      onError(error instanceof Error ? error.message : 'Check the sale price.');
      return;
    }
    const changes: GiftUpdate = {
      notes: optional('notes'),
      quantity: Number(data.get('quantity')),
      sale_price: salePrice,
      purchase_date: optional('purchase_date'),
      additional_urls: urls,
      store_ids: stores,
      description: optional('description'),
      priority: data.get('priority') as GiftPriority,
      purchaser_id: people ? Number(data.get('purchaser_id')) || null : gift.purchaser_id ?? null,
      source: optional('source'),
    };
    const original: Record<string, unknown> = {
      ...gift,
      purchaser_id: gift.purchaser_id ?? null,
      sale_price: gift.sale_price == null ? null : Number(gift.sale_price),
      store_ids: gift.stores?.map((store) => store.id) ?? [],
    };
    for (const key of Object.keys(changes) as (keyof GiftUpdate)[]) {
      if (JSON.stringify(changes[key]) === JSON.stringify(original[key])) delete changes[key];
    }
    save(changes);
  }

  return <form id="gift-more-details" className={styles.details} onSubmit={submit}>
    <Textarea label="Notes" name="notes" defaultValue={gift.notes ?? ''} />
    <Input label="Quantity" name="quantity" type="number" min="1" required defaultValue={gift.quantity} />
    <Input label="Sale price" name="sale_price" type="number" min="0" step="0.01" defaultValue={gift.sale_price ?? ''} />
    <Input label="Purchase date" name="purchase_date" type="date" defaultValue={gift.purchase_date ?? ''} />
    <UrlListInput label="Extra links" value={urls} onChange={setUrls} disabled={busy} />
    <details>
      <summary>More stores</summary>
      <CatalogPicker kind="store" hideHeading value={stores} initial={gift.stores}
        onChange={setStores} onBusyChange={onBusyChange} />
    </details>
    <Textarea label="Description" name="description" defaultValue={gift.description ?? ''} />
    <label>Priority
      <select name="priority" defaultValue={gift.priority}>
        <option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option>
      </select>
    </label>
    <label>Purchaser
      <select key={people ? "loaded" : "loading"} name="purchaser_id" defaultValue={gift.purchaser_id ?? ''} disabled={!people}>
        <option value="">Unassigned</option>
        {people?.items.map((person) => <option key={person.id} value={person.id}>{person.display_name}</option>)}
      </select>
    </label>
    <Input label="Source" name="source" defaultValue={gift.source ?? ''} />
  </form>;
}

function EditGiftSheet({ gift: initialGift, onClose, onSuccess }: Omit<GiftEditModalProps, 'isOpen'>) {
  const [lastUpdated, setLastUpdated] = useState<Gift>();
  const gift = lastUpdated && lastUpdated.updated_at >= initialGift.updated_at ? lastUpdated : initialGift;
  const [page, setPage] = useState<number | 'details'>();
  const [draft, setDraft] = useState(() => giftDraft(gift));
  const [childBusy, setChildBusy] = useState(false);
  const [error, setError] = useState('');
  const saving = useRef(false);
  const { recipients } = useGiftRecipients();
  const { data: brands } = useCatalogDirectory('brand');
  const update = useUpdateGift(gift.id);
  const lookup = useGiftLookup();
  const brand = brands?.find((entry) => entry.id === draft.brandChoice)
    ?? (gift.brand?.id === draft.brandChoice ? gift.brand : undefined);
  const busy = childBusy || update.isPending;

  const names = recipients.filter((person) => giftDraft(gift).personIds.includes(person.id))
    .map((person) => person.display_name);
  const summaries = [
    [gift.name, ...names].join(' · '),
    gift.stores?.map((store) => store.name).join(', ') || gift.source || 'No store',
    gift.brand?.name ?? 'No brand',
    priceStatus(gift.price, gift.status),
    gift.image_url ? 'Photo' : gift.brand && ['selected', 'purchased'].includes(gift.status)
      ? `${gift.brand.name} picture` : 'No photo',
  ];

  function open(next?: number | 'details') {
    setError('');
    setDraft(giftDraft(gift));
    setPage(next);
  }

  async function save(changes: GiftUpdate) {
    if (busy || saving.current) return;
    setError('');
    saving.current = true;
    try {
      if (Object.keys(changes).length) {
        setLastUpdated(await update.mutateAsync(changes));
        onSuccess?.();
      }
      open();
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Could not update the gift.');
    } finally {
      saving.current = false;
    }
  }

  function saveStep() {
    const initial = giftDraft(gift);
    try {
      switch (page) {
        case 0: {
          const changes: GiftUpdate = {};
          if (draft.name.trim() !== gift.name) changes.name = draft.name.trim();
          if (draft.url !== initial.url) changes.url = normalizedGiftLink(draft.url);
          if (JSON.stringify(draft.personIds) !== JSON.stringify(initial.personIds)) {
            changes.person_ids = draft.personIds;
          }
          void save(changes);
          break;
        }
        case 1:
          void save(JSON.stringify(draft.storeIds) === JSON.stringify(initial.storeIds)
            ? {} : { store_ids: draft.storeIds });
          break;
        case 2:
          void save(draft.brandChoice === initial.brandChoice ? {} : { brand_id: draft.brandChoice });
          break;
        case 3:
          void save({
            ...(draft.price !== initial.price ? { price: giftPrice(draft.price) } : {}),
            ...(draft.status !== initial.status ? { status: draft.status } : {}),
            ...(draft.occurrenceId !== initial.occurrenceId ? { occurrence_id: draft.occurrenceId } : {}),
          });
          break;
        case 4:
          void save(draft.imageUrl === initial.imageUrl ? {} : { image_url: draft.imageUrl });
          break;
      }
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Check the gift details.');
    }
  }

  async function applyLookup(changes: GiftUpdate) {
    const updated = await update.mutateAsync(changes);
    setLastUpdated(updated);
    const applied = giftDraft(updated);
    setDraft((current) => ({
      ...current,
      ...(changes.image_url !== undefined ? { imageUrl: applied.imageUrl } : {}),
      ...(changes.price !== undefined ? { price: applied.price } : {}),
      ...(changes.store_ids !== undefined ? { storeIds: applied.storeIds } : {}),
    }));
    onSuccess?.();
  }

  if (lookup.view) return <GiftLookup view={lookup.view} onClose={lookup.close}
    onPicture={(image_url) => applyLookup({ image_url })}
    onOffer={(offer, store) => applyLookup({
      price: Number(offer.price),
      store_ids: [...new Set([...(gift.stores?.map(({ id }) => id) ?? []), store.id])],
    })} />;

  if (page === undefined) return <GiftSheet title="Edit" onClose={onClose}
    footer={<button type="button" className={styles.primary} onClick={onClose}>Done</button>}>
    <div className={styles.rows}>
      {steps.map(({ row }, index) => (
        <button key={row} type="button" onClick={() => open(index)}>
          <span><strong>{row}</strong><small>{summaries[index]}</small></span><span aria-hidden="true">›</span>
        </button>
      ))}
    </div>
    <button type="button" className={`${styles.soft} ${styles.moreDetails}`} onClick={() => open('details')}>More details</button>
    {lookup.enabled && <div className={lookupStyles.editOffer}>
      <LookupButton label="Find pictures and prices" premium={lookup.premium}
        onClick={() => void lookup.open(gift.id)} />
    </div>}
  </GiftSheet>;

  const details = page === 'details';
  return <GiftSheet title={details ? 'More details' : 'Edit gift'} step={details ? undefined : page}
    onClose={() => open()} busy={busy} error={error} footer={<>
      <button type="button" className={styles.quiet} disabled={busy} onClick={() => open()}>Cancel</button>
      {details
        ? <button type="submit" form="gift-more-details" className={styles.primary} disabled={busy}>Done</button>
        : <button type="button" className={styles.primary} disabled={busy || !draft.name.trim()}
          onClick={saveStep}>Done</button>}
    </>}>
    {details ? <MoreDetails gift={gift} save={save} busy={busy} onBusyChange={setChildBusy} onError={setError} />
      : <GiftStep key={page} step={page} draft={draft} brand={brand} gift={gift}
        lookupAction={lookup.enabled && <LookupButton pictureStep label="Find pictures"
          premium={lookup.premium} disabled={busy} onClick={() => void lookup.open(gift.id)} />}
        onBusyChange={setChildBusy} onChange={(changes) => setDraft((current) => ({ ...current, ...changes }))} />}
  </GiftSheet>;
}

export function GiftEditModal({ isOpen, ...props }: GiftEditModalProps) {
  return isOpen ? <EditGiftSheet key={props.gift.id} {...props} /> : null;
}
