'use client';

import { useCallback, useId, useRef, useState, type ClipboardEventHandler, type ReactNode, type Ref } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { GiftImage } from '@/components/common/GiftImage';
import { Input } from '@/components/ui/input';
import { ImagePicker } from '@/components/ui/image-picker';
import { StickerAvatar } from '@/components/ui/sticker-avatar';
import { usePersons } from '@/hooks/usePersons';
import { usePersonBindings } from '@/hooks/usePersonBindings';
import { useOccurrences } from '@/hooks/useGifting';
import { dateLabel } from '@/components/gifting/shared';
import { formatPrice } from '@/lib/utils';
import type { ClosetState } from '@/lib/api/gifting';
import type { CatalogEntry, Gift, GiftStatus } from '@/types';
import { CatalogPicker } from './CatalogPicker';
import { GiftStatusHolidays, statusManagedInHoliday } from './GiftStatusHolidays';
import styles from './gift-sheet.module.css';

export const steps = [
  { row: 'Name and who', title: 'What is it, and who is it for?' },
  { row: 'Store', title: 'Where is it from?' },
  { row: 'Brand', title: 'What brand?' },
  { row: 'Price and status', title: 'Price and where it stands' },
  { row: 'Picture', title: 'Picture' },
] as const;

export const statusOptions = [
  { value: 'idea', label: 'Idea', symbol: '✧' },
  { value: 'selected', label: 'To buy', symbol: '＋' },
  { value: 'purchased', label: 'Bought', symbol: '✓' },
] as const;

export interface GiftDraft {
  name: string;
  url: string;
  personIds: number[];
  storeIds: number[];
  brandChoice: number | null | undefined;
  price: string;
  pulledPrice?: string;
  pulledStore?: CatalogEntry;
  pulledBrand?: CatalogEntry;
  status: GiftStatus;
  occurrenceId?: number;
  imageUrl: string | null;
}

export function giftDraft(gift?: Gift): GiftDraft {
  return {
    name: gift?.name ?? '',
    url: gift?.url ?? '',
    personIds: gift?.gift_people?.filter((link) => link.role === 'recipient').map((link) => link.person_id)
      ?? gift?.person_ids ?? [],
    storeIds: gift?.stores?.map((store) => store.id) ?? [],
    brandChoice: gift ? gift.brand_id ?? null : undefined,
    price: gift?.price?.toString() ?? '',
    status: gift?.status ?? 'idea',
    occurrenceId: gift?.status_holidays?.length === 1 ? gift.status_holidays[0].id : undefined,
    imageUrl: gift?.image_url ?? null,
  };
}

export function useGiftRecipients() {
  const bindings = usePersonBindings();
  const people = usePersons({ limit: 100 });
  return {
    recipients: bindings.data
      ? (people.data?.items ?? []).filter((person) => person.id !== bindings.data.viewer_person_id)
      : [],
    unavailable: bindings.isError || people.isError,
  };
}

export function normalizedGiftLink(value: string) {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const url = new URL(/^[\w+.-]+:\/\//.test(trimmed) ? trimmed : `https://${trimmed}`);
  if (!['https:', 'http:'].includes(url.protocol) || !url.hostname || url.username || url.password) {
    throw new Error('Enter a website link starting with https:// or http://.');
  }
  return url.href;
}

export function GiftSheet({
  title, step, onBack, onClose, onStep, busy, children, footer, error,
}: {
  title: string;
  step?: number;
  onBack?: () => void;
  onClose: () => void;
  onStep?: (step: number) => void;
  busy?: boolean;
  children: ReactNode;
  footer?: ReactNode;
  error?: string;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const focusHeading = useCallback(() => {
    if (scroll.current) scroll.current.scrollTop = 0;
    heading.current?.focus({ preventScroll: true });
  }, []);
  const mountHeading = useCallback((node: HTMLHeadingElement | null) => {
    heading.current = node;
    if (node) focusHeading();
  }, [focusHeading]);
  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className={styles.overlay} />
        <Dialog.Content className={styles.sheet} aria-describedby={undefined}
          onOpenAutoFocus={(event) => { event.preventDefault(); focusHeading(); }}>
          <header className={styles.header}>
            <div className={styles.headerActions}>
              <Dialog.Close type="button" aria-label="Close gift sheet" disabled={busy}>×</Dialog.Close>
              {onBack && <button type="button" onClick={onBack} disabled={busy}>‹ Back</button>}
            </div>
            <Dialog.Title asChild><span className={step === undefined ? styles.srOnly : styles.desktopTitle}>{title}</span></Dialog.Title>
            {step !== undefined && onStep && (
              <div className={styles.counter} aria-label={`Step ${step + 1} of ${steps.length}`}>
                {step + 1} of {steps.length}
                <div aria-hidden="true">{steps.map(({ row }, index) => (
                  <span key={row} data-current={index === step} data-complete={index < step} />
                ))}</div>
              </div>
            )}
          </header>
          <div className={styles.layout}>
            {step !== undefined && onStep && (
              <nav className={styles.rail} aria-label="Add gift steps">
                {steps.map(({ row }, index) => (
                  <button type="button" key={row} aria-current={index === step ? 'step' : undefined}
                    disabled={busy || index >= step} onClick={() => onStep(index)}>
                    <span>{index + 1}</span>{row}
                  </button>
                ))}
              </nav>
            )}
            <div className={styles.scroll} ref={scroll}>
              <h2 key={step === undefined ? title : `heading-${step}`} ref={mountHeading} tabIndex={-1} className={styles.heading}>
                {step === undefined ? title : steps[step].title}
              </h2>
              {children}
            </div>
          </div>
          {(footer || error) && (
            <div className={styles.bottom}>
              {error && <p className={styles.error} role="alert">{error}</p>}
              {footer && <footer className={styles.footer}>{footer}</footer>}
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function GiftLook({ name, imageUrl, brand, status }: {
  name: string;
  imageUrl?: string | null;
  brand?: CatalogEntry | null;
  status: GiftStatus | ClosetState;
}) {
  return (
    <GiftImage src={imageUrl} alt={name} brand={brand} status={status}
      sizes="240px" className={styles.look} imageClassName={styles.lookPhoto} />
  );
}

export function GiftStep({
  step, draft, onChange, brand, guessed, gift, onBusyChange, nameRef, onLinkPaste, linkFeedback, lookupAction,
}: {
  step: number;
  draft: GiftDraft;
  onChange: (changes: Partial<GiftDraft>) => void;
  brand?: CatalogEntry | null;
  guessed?: CatalogEntry;
  gift?: Gift;
  onBusyChange: (busy: boolean) => void;
  nameRef?: Ref<HTMLInputElement>;
  onLinkPaste?: ClipboardEventHandler<HTMLInputElement>;
  linkFeedback?: ReactNode;
  lookupAction?: ReactNode;
}) {
  const { recipients, unavailable } = useGiftRecipients();
  const { data: holidays } = useOccurrences();
  const [morePeople, setMorePeople] = useState(false);
  const label = useId();
  const existingHolidays = gift?.status_holidays ?? [];
  const visiblePeople = morePeople ? recipients : recipients.slice(0, 8);
  const selectableHolidays = holidays?.filter((holiday) => !holiday.closed) ?? [];

  switch (step) {
    case 0:
      return <>
        <Input ref={nameRef} label="Name (required)" value={draft.name} maxLength={255}
          onChange={(event) => onChange({ name: event.target.value })} />
        <fieldset className={styles.people}>
          <legend>Who is it for?</legend>
          {unavailable && <p role="status">Recipients unavailable.</p>}
          <div className={styles.chips}>
            {visiblePeople.map((person) => (
              <button key={person.id} type="button" aria-pressed={draft.personIds.includes(person.id)}
                onClick={() => onChange({ personIds: draft.personIds.includes(person.id)
                  ? draft.personIds.filter((id) => id !== person.id) : [...draft.personIds, person.id] })}>
                <StickerAvatar name={person.display_name} photo={person.photo_url} />
                {person.display_name}
              </button>
            ))}
            {recipients.length > 8 && <button type="button" onClick={() => setMorePeople(!morePeople)}>
              {morePeople ? 'Fewer people' : 'More people'}
            </button>}
          </div>
        </fieldset>
        <div className={styles.link}><Input label="or paste a link" type="text" inputMode="url"
          maxLength={2048} value={draft.url} onPaste={onLinkPaste}
          onChange={(event) => onChange({ url: event.target.value })} />{linkFeedback}</div>
      </>;
    case 1:
      return <CatalogPicker kind="store" hideHeading value={draft.storeIds} initial={draft.pulledStore ? [draft.pulledStore] : gift?.stores}
        onChange={(storeIds) => onChange({ storeIds })} onBusyChange={onBusyChange} />;
    case 2:
      return <CatalogPicker kind="brand" hideHeading value={brand?.id ?? null} guessed={guessed}
        initial={draft.pulledBrand ? [draft.pulledBrand] : gift?.brand ? [gift.brand] : undefined}
        onChange={(brandChoice) => onChange({ brandChoice })} onBusyChange={onBusyChange} />;
    case 3:
      return <>
        <div className={styles.priceField}>
          <Input label="Price" type="number" min="0" step="0.01" inputMode="decimal" placeholder="0.00"
            className={styles.priceInput} value={draft.price} onChange={(event) => onChange({ price: event.target.value, pulledPrice: undefined })} />
          <span aria-hidden="true">$</span>
        </div>
        {draft.pulledPrice && <p className={styles.priceHint}>
          The shop showed {draft.pulledPrice}. Enter a confirmed price in dollars to save it.
        </p>}
        {statusManagedInHoliday(existingHolidays) ? <GiftStatusHolidays holidays={existingHolidays} /> : (
          <fieldset className={styles.status}>
            <legend>Status</legend>
            {draft.status === 'received' && <p>Currently received</p>}
            <div className={styles.statusChoices}>
              {statusOptions.map(({ value, symbol, label: name }) => (
                <button key={value} type="button" aria-pressed={draft.status === value}
                  onClick={() => onChange({ status: value })}>
                  <span aria-hidden="true">{symbol}</span>{name}
                </button>
              ))}
            </div>
          </fieldset>
        )}
        <div className={styles.holiday}>
          <label htmlFor={label}>Holiday</label>
          {existingHolidays.length && !gift?.holiday_can_move ? <ul>{existingHolidays.map((holiday) => (
            <li key={holiday.id}><a href={`/events/${holiday.id}`}>{holiday.name} · {dateLabel(holiday.date)}</a></li>
          ))}</ul> : (
            <select id={label} value={draft.occurrenceId ?? ''}
              disabled={!draft.personIds.length} onChange={(event) => onChange({
                occurrenceId: Number(event.target.value) || undefined,
              })}>
              {!existingHolidays.length && <option value="">No holiday</option>}
              {existingHolidays.filter((holiday) => !selectableHolidays.some(({ id }) => id === holiday.id))
                .map((holiday) => <option key={holiday.id} value={holiday.id}>
                  {holiday.name} · {dateLabel(holiday.date)}
                </option>)}
              {selectableHolidays.map((holiday) => <option key={holiday.id} value={holiday.id}>
                {holiday.name} · {dateLabel(holiday.date)}
              </option>)}
            </select>
          )}
          {!existingHolidays.length && !draft.personIds.length && <small>Choose a recipient to add a holiday.</small>}
        </div>
      </>;
    case 4:
      return <>
        <figure className={styles.picture}>
          <GiftLook name={draft.name} imageUrl={draft.imageUrl} brand={brand} status={draft.status} />
          <figcaption>This is how it looks for now</figcaption>
        </figure>
        <ImagePicker compact compactAction={lookupAction} value={draft.imageUrl} onChange={(imageUrl) => onChange({ imageUrl })}
          onUploadingChange={onBusyChange} className={styles.pictureActions} />
      </>;
    default:
      return null;
  }
}

export function giftPrice(value: string) {
  if (!value) return null;
  if (!/^\d*\.?\d{0,2}$/.test(value) || !Number.isFinite(Number(value)) || value === '.') {
    throw new Error('Enter a price with up to two decimal places.');
  }
  return Number(value);
}

export function priceStatus(price: number | null, status: GiftStatus) {
  const label = statusOptions.find(({ value }) => value === status)?.label ?? 'Received';
  return price == null ? label : `$${formatPrice(price)} · ${label}`;
}
