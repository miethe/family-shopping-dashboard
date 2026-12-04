'use client';

import { useRef, useState, type ClipboardEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useUpdateGift } from '@/hooks/useGift';
import { useCreateGift } from '@/hooks/useGifts';
import { useOccurrences } from '@/hooks/useGifting';
import { StickerAvatar } from '@/components/ui/sticker-avatar';
import { useBrandGuess, useCatalogDirectory } from '@/hooks/useCatalog';
import { previewGiftLink, pulledPrice, type GiftLinkPreview } from '@/lib/api/gift-preview';
import { giftingApi } from '@/lib/api/gifting';
import { formatPrice } from '@/lib/utils';
import type { Gift } from '@/types';
import {
  GiftLook, GiftSheet, GiftStep, giftDraft, giftPrice, normalizedGiftLink, steps, useGiftRecipients,
} from './GiftSheet';
import { GiftLinkCard } from './GiftLinkCard';
import { GiftLookup, LookupButton, useGiftLookup } from './GiftLookup';
import lookupStyles from './gift-lookup.module.css';
import styles from './gift-sheet.module.css';

export interface AddGiftModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess?: () => void;
}

function SavedShelf({ gift, occurrenceId }: { gift: Gift; occurrenceId?: number }) {
  const { recipients } = useGiftRecipients();
  const { data: holidays } = useOccurrences();
  const holiday = holidays?.find(({ id }) => id === occurrenceId);
  const people = recipients.filter((person) => gift.person_ids.includes(person.id));
  const { data: closet } = useQuery({
    queryKey: ['gifting', 'closet', occurrenceId],
    queryFn: () => giftingApi.closet(occurrenceId!),
    enabled: Boolean(occurrenceId && people.length),
  });
  const placementIds = new Set(gift.holiday_placement_ids ?? []);

  const savedCard = <article className={styles.savedGift}>
    <GiftLook name={gift.name} imageUrl={gift.image_url} brand={gift.brand} status={gift.status} />
    <strong>{gift.name}</strong>
    {gift.price != null && <span>${formatPrice(gift.price)}</span>}
  </article>;

  if (!people.length) return <section className={styles.shelf} aria-label="Saved gift">{savedCard}</section>;

  return people.map((person) => {
    const shelf = closet?.shelves.find((row) => row.person_id === person.id && !row.is_own);
    const budget = holiday?.envelopes?.find((row) => row.person_id === person.id && !row.is_own);
    const others = shelf?.gifts.filter((row) => !placementIds.has(row.id)) ?? [];
    const count = others.reduce((total, row) => total + row.quantity, gift.quantity);
    const total = others.reduce((cents, row) => cents + Math.round(Number(row.price) * 100) * row.quantity,
      Math.round(Number(gift.price) * 100) * gift.quantity);
    return (
      <section key={person.id} className={styles.shelf} aria-label={`${person.display_name}’s shelf`}>
        <div className={styles.shelfTitle}>
          <strong><StickerAvatar name={person.display_name} photo={person.photo_url} />{person.display_name}</strong>
          {shelf && <span>
            {count} {count === 1 ? 'gift' : 'gifts'} · ${formatPrice(total / 100)}
            {budget?.money_allowance != null && ` of $${formatPrice(budget.money_allowance)}`}
          </span>}
        </div>
        {!!budget?.count_allowance && <p className={styles.shelfProgress}>
          <progress max={budget.count_allowance} value={Math.min(count, budget.count_allowance)}
            aria-label="Gift count" />
          {count} of {budget.count_allowance}
        </p>}
        <div className={styles.shelfGifts}>
          {others.map((row) => <article key={row.id} className={styles.savedGift}>
            <GiftLook name={row.name} imageUrl={row.image_url} brand={row.brand} status={row.state} />
            <strong>{row.name}</strong>
            {row.price != null && <span>${formatPrice(row.price)}</span>}
          </article>)}
          {savedCard}
        </div>
      </section>
    );
  });
}

function AddGiftSheet({ onClose, onSuccess }: Omit<AddGiftModalProps, 'isOpen'>) {
  const [step, setStep] = useState(0);
  const [draft, setDraft] = useState(() => giftDraft());
  const [saved, setSaved] = useState<Gift>();
  const [childBusy, setChildBusy] = useState(false);
  const [error, setError] = useState('');
  const [linkResult, setLinkResult] = useState<GiftLinkPreview | 'loading' | 'shop_refused'>();
  const linkRequest = useRef(0);
  const nameInput = useRef<HTMLInputElement>(null);
  const submitting = useRef(false);
  const create = useCreateGift();
  const update = useUpdateGift(saved?.id ?? 0);
  const lookup = useGiftLookup();
  const guessed = useBrandGuess(draft.name);
  const { data: brands } = useCatalogDirectory('brand');
  const brand = draft.brandChoice === undefined ? guessed
    : brands?.find((entry) => entry.id === draft.brandChoice)
      ?? (draft.pulledBrand?.id === draft.brandChoice ? draft.pulledBrand : undefined);
  const busy = childBusy || create.isPending;
  const canSave = Boolean(draft.name.trim()) && !busy;

  function clearPreview() {
    linkRequest.current += 1;
    setLinkResult(undefined);
  }

  async function pasteLink(event: ClipboardEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const pasted = event.clipboardData.getData('text').trim();
    if (!pasted) return;
    event.preventDefault();
    const value = (input.value.slice(0, input.selectionStart ?? 0) + pasted
      + input.value.slice(input.selectionEnd ?? input.value.length)).slice(0, 2048);
    const request = ++linkRequest.current;
    setDraft((current) => ({ ...current, url: value }));
    setLinkResult('loading');
    try {
      const url = normalizedGiftLink(value);
      const result = url && await previewGiftLink(url);
      if (request === linkRequest.current) {
        setLinkResult(result && result.status === 'preview' ? result : 'shop_refused');
      }
    } catch {
      if (request === linkRequest.current) setLinkResult('shop_refused');
    }
  }

  function acceptLink(preview: GiftLinkPreview) {
    const canUsePrice = preview.price !== null && !preview.price_unsure && preview.currency === 'USD';
    setDraft((current) => ({
      ...current,
      name: current.name.trim() ? current.name : preview.title ?? current.name,
      imageUrl: preview.image_url ?? current.imageUrl,
      price: canUsePrice ? preview.price! : current.price,
      pulledPrice: preview.price !== null && !canUsePrice && !current.price
        ? pulledPrice(preview.price, preview.currency, preview.price_unsure) : undefined,
      storeIds: preview.store ? [...new Set([...current.storeIds, preview.store.id])] : current.storeIds,
      pulledStore: preview.store ?? current.pulledStore,
      brandChoice: preview.brand_guess?.id ?? current.brandChoice,
      pulledBrand: preview.brand_guess ?? current.pulledBrand,
    }));
    clearPreview();
    nameInput.current?.focus();
  }

  function goTo(index: number) {
    setError('');
    setStep(index);
  }

  async function save() {
    if (!canSave || submitting.current) return;
    setError('');
    submitting.current = true;
    try {
      const gift = await create.mutateAsync({
        name: draft.name.trim(),
        url: normalizedGiftLink(draft.url),
        person_ids: draft.personIds,
        store_ids: draft.storeIds,
        brand_id: brand?.id ?? null,
        price: giftPrice(draft.price),
        status: draft.status,
        occurrence_id: draft.personIds.length ? draft.occurrenceId : undefined,
        image_url: draft.imageUrl,
      });
      setSaved(gift);
      onSuccess?.();
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Could not save the gift.');
    } finally {
      submitting.current = false;
    }
  }

  if (lookup.view) return <GiftLookup view={lookup.view} onClose={lookup.close}
    onPicture={async (imageUrl) => {
      if (saved) setSaved(await update.mutateAsync({ image_url: imageUrl }));
      else setDraft((current) => ({ ...current, imageUrl }));
    }}
    onOffer={async (offer, store) => {
      const existingIds = saved ? saved.stores?.map(({ id }) => id) ?? [] : draft.storeIds;
      const storeIds = [...new Set([...existingIds, store.id])];
      if (saved) {
        setSaved(await update.mutateAsync({ price: Number(offer.price), store_ids: storeIds }));
      } else {
        setDraft((current) => ({ ...current, price: offer.price, storeIds, pulledStore: store, pulledPrice: undefined }));
      }
    }} />;

  if (saved) return <GiftSheet title="Saved" onClose={onClose} footer={<>
    <button type="button" className={styles.soft} onClick={() => {
      setSaved(undefined);
      setDraft(giftDraft());
      clearPreview();
      goTo(0);
    }}>Add another</button>
    <button type="button" className={styles.primary} onClick={onClose}>Done</button>
  </>}>
    <SavedShelf gift={saved} occurrenceId={draft.occurrenceId} />
    {lookup.enabled && <div className={lookupStyles.card}>
      <LookupButton label="Find pictures and prices for this" premium={lookup.premium}
        onClick={() => void lookup.open(saved.id)} />
    </div>}
  </GiftSheet>;

  const last = step === steps.length - 1;
  return <GiftSheet title="Add gift" step={step} onClose={onClose} busy={busy} error={error}
    onBack={step > 0 ? () => goTo(step - 1) : undefined} onStep={goTo}
    footer={<>
      {step === 0
        ? <button type="button" className={styles.soft} disabled={!canSave} onClick={save}>{draft.status === 'idea' ? 'Save idea' : 'Save'}</button>
        : <button type="button" className={styles.quiet} disabled={busy}
          onClick={last ? save : () => goTo(step + 1)}>Skip</button>}
      <div className={styles.forward}>
        {step > 0 && <button type="button" className={last ? styles.primary : styles.soft}
          disabled={!canSave} onClick={save}>{create.isPending ? 'Saving…' : 'Save'}</button>}
        {!last && <button type="button" className={styles.primary} disabled={!canSave}
          onClick={() => goTo(step + 1)}>Next</button>}
      </div>
    </>}>
    <GiftStep key={step} step={step} draft={draft} brand={brand} guessed={guessed}
      lookupAction={lookup.enabled && <LookupButton pictureStep label="Find pictures"
        premium={lookup.premium} disabled={!canSave} onClick={() => void lookup.open({
          name: draft.name.trim(), brand_id: brand?.id, store_id: draft.storeIds[0],
        })} />}
      nameRef={nameInput} onLinkPaste={pasteLink} linkFeedback={
        linkResult === 'loading' ? <p className={styles.linkNotice} role="status">Checking the shop…</p>
          : linkResult === 'shop_refused' ? <p className={styles.linkRefusal} role="status">
            That shop would not share details. We kept the link.
          </p> : linkResult && <GiftLinkCard preview={linkResult}
            onAccept={() => acceptLink(linkResult)} onFix={() => {
              clearPreview();
              nameInput.current?.focus();
            }} />
      }
      onBusyChange={setChildBusy} onChange={(changes) => {
        if (changes.url !== undefined) clearPreview();
        setDraft((current) => ({
          ...current, ...changes,
          ...(changes.personIds?.length === 0 ? { occurrenceId: undefined } : {}),
        }));
      }} />
  </GiftSheet>;
}

export function AddGiftModal({ isOpen, ...props }: AddGiftModalProps) {
  return isOpen ? <AddGiftSheet {...props} /> : null;
}
