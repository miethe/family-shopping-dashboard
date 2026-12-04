'use client';

import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { CheckIcon, GiftIcon, ShoppingCartIcon, SparklesIcon } from '@/components/layout/icons';
import { Image as ImageIcon } from '@/components/ui/icons';
import { CatalogMark } from '@/components/common/CatalogMark';
import { useCreateCatalogEntry } from '@/hooks/useCatalog';
import { ApiError } from '@/lib/api/client';
import {
  lookupAvailability, lookupGift, type LookupOffer, type LookupResults, type LookupTarget,
} from '@/lib/api/gift-lookup';
import { pulledPrice } from '@/lib/api/gift-preview';
import type { CatalogEntry } from '@/types';
import { GiftSheet } from './GiftSheet';
import sheet from './gift-sheet.module.css';
import styles from './gift-lookup.module.css';

type LookupView = LookupResults | { status: 'premium_required' | 'loading' | 'error' };

export function useGiftLookup() {
  const { data, refetch } = useQuery({
    queryKey: ['gift-lookup', 'availability'],
    queryFn: lookupAvailability,
    gcTime: 0,
  });
  const [view, setView] = useState<LookupView>();
  const request = useRef(0);

  function close() {
    request.current += 1;
    setView(undefined);
  }

  async function open(target: LookupTarget) {
    if (!data || data.status === 'off') return;
    if (data.status === 'premium_required') {
      setView({ status: 'premium_required' });
      return;
    }
    const id = ++request.current;
    setView({ status: 'loading' });
    try {
      const result = await lookupGift(target);
      if (request.current === id) setView(result);
    } catch (error) {
      if (request.current !== id) return;
      if (error instanceof ApiError && error.code === 'FEATURE_OFF') {
        close();
        void refetch();
      } else {
        setView({ status: 'error' });
      }
    }
  }

  return {
    enabled: Boolean(data && data.status !== 'off'),
    premium: data?.status === 'premium_required',
    view, open, close,
  };
}

export function LookupButton({ label, premium, onClick, pictureStep, disabled }: {
  label: string;
  premium: boolean;
  onClick: () => void;
  pictureStep?: boolean;
  disabled?: boolean;
}) {
  return <button type="button" disabled={disabled}
    className={pictureStep ? undefined : `${sheet.soft} ${styles.offerButton}`} onClick={onClick}>
    <span>{!pictureStep && <SparklesIcon className="size-[17px]" />}{label}</span>
    {premium && <span className={styles.premium}>Premium</span>}
    {pictureStep && <span aria-hidden="true">›</span>}
  </button>;
}

export function GiftLookup({ view, onClose, onPicture, onOffer }: {
  view: LookupView;
  onClose: () => void;
  onPicture: (image: string) => void | Promise<void>;
  onOffer: (offer: LookupOffer, store: CatalogEntry) => void | Promise<void>;
}) {
  const [picked, setPicked] = useState<{ picture?: string; offer?: string }>({});
  const [busy, setBusy] = useState(false);
  const applying = useRef(false);
  const [error, setError] = useState('');
  const createStore = useCreateCatalogEntry('store');

  async function apply(action: () => void | Promise<void>, selection: typeof picked) {
    if (applying.current) return;
    applying.current = true;
    setBusy(true);
    setError('');
    try {
      await action();
      setPicked((previous) => ({ ...previous, ...selection }));
    } catch {
      setError('Could not apply that choice. Try again.');
    } finally {
      applying.current = false;
      setBusy(false);
    }
  }

  if (view.status === 'premium_required') {
    return <GiftSheet title="Find pictures" onClose={onClose} footer={
      <button className={`${sheet.soft} ${styles.full}`} type="button" onClick={onClose}>Not now</button>
    }>
      <div className={styles.premiumArt} aria-hidden="true"><span><GiftIcon /></span></div>
      <span className={styles.premium}>Premium</span>
      <ul className={styles.benefits}>
        <li><ImageIcon aria-hidden="true" />Find pictures for this gift.</li>
        <li><ShoppingCartIcon />See stores and prices together.</li>
        <li><CheckIcon />Choose what to keep.</li>
      </ul>
    </GiftSheet>;
  }

  const result = view.status === 'results' ? view : undefined;
  const empty = result && !result.pictures.length && !result.seen_at.length;
  return <GiftSheet title="Find pictures and prices" onClose={onClose} busy={busy} error={error}>
    {view.status === 'loading' && <p role="status">Looking up pictures and prices…</p>}
    {view.status === 'error' && <p role="alert">Could not look this up. Try again.</p>}
    {result && <>
      {empty && <p role="status">Nothing good found.</p>}
      {!!result.pictures.length && <section aria-label="Pictures">
        <h3 className={styles.sectionTitle}>Pictures</h3>
        <div className={styles.pictures}>
          {result.pictures.map((image, index) => <button key={image} type="button" disabled={busy}
            aria-label={`Use picture ${index + 1}`} aria-pressed={picked.picture === image}
            onClick={() => void apply(() => onPicture(image), { picture: image })}>
            {/* Remote images load in the browser, outside the server image optimizer. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={image} alt="" referrerPolicy="no-referrer" />
            {picked.picture === image && <span className={styles.selected}><CheckIcon className="size-[13px]" /></span>}
          </button>)}
        </div>
      </section>}
      <button className={styles.none} type="button" disabled={busy} onClick={onClose}>
        None of these
      </button>
      {!!result.seen_at.length && <section aria-label="Seen at">
        <h3 className={styles.sectionTitle}>Seen at</h3>
        <ul className={styles.stores}>
          {result.seen_at.map((offer) => {
            const name = typeof offer.store === 'string' ? offer.store : offer.store.name;
            return <li key={offer.url}>
              <CatalogMark url={typeof offer.store === 'string' ? undefined : offer.store.mark_url}
                alt="" className={styles.mark} fallback={<span aria-hidden="true" className={styles.mark}>
                  <ShoppingCartIcon className="size-[17px]" />
                </span>} />
              <strong>{name}</strong>
              <span className={styles.amount}>{pulledPrice(offer.price, offer.currency, offer.price_unsure)}</span>
              {offer.currency === 'USD' && <button type="button" className={sheet.soft}
                disabled={busy || picked.offer === offer.url}
                onClick={() => void apply(async () => {
                  const store = typeof offer.store === 'string'
                    ? await createStore.mutateAsync(offer.store) : offer.store;
                  await onOffer(offer, store);
                }, { offer: offer.url })}>
                {picked.offer === offer.url ? 'Price and store applied' : 'Use price and store'}
              </button>}
              {offer.currency !== 'USD' && <small className={styles.currencyNote}>Gift prices are saved in USD.</small>}
            </li>;
          })}
        </ul>
      </section>}
      <p className={styles.timestamp}>Looked up <time dateTime={result.looked_up_at}>
        {Date.now() - Date.parse(result.looked_up_at) < 60_000 ? 'just now'
          : new Date(result.looked_up_at).toLocaleString()}
      </time></p>
    </>}
  </GiftSheet>;
}
