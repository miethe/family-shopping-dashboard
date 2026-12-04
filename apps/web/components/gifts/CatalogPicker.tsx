'use client';

import { useEffect, useId, useState } from 'react';
import {
  useCatalogDirectory, useCatalogRecents, useCreateCatalogEntry,
} from '@/hooks/useCatalog';
import { apiClient } from '@/lib/api/client';
import type { CatalogEntry } from '@/types';
import styles from './catalog-picker.module.css';

const starterNames = {
  store: ['Amazon', 'Target', 'Walmart', 'Etsy', 'Best Buy', 'Costco', 'IKEA', 'Barnes & Noble'],
  brand: ['Crayola', 'LEGO', 'Melissa & Doug', 'Nintendo', 'Fisher-Price', 'Hasbro', 'Jellycat', 'Nike'],
};
const colors = [styles.butter, styles.pink, styles.mint, styles.lavender];

type CatalogPickerProps = { hideHeading?: boolean; onBusyChange?: (busy: boolean) => void } & (
  | { kind: 'store'; value: number[]; onChange: (ids: number[]) => void; initial?: CatalogEntry[] }
  | { kind: 'brand'; value: number | null; onChange: (id: number | null) => void;
      initial?: CatalogEntry[]; guessed?: CatalogEntry });

function EntryMark({ entry, color }: { entry: CatalogEntry; color: string }) {
  const [failed, setFailed] = useState<string | null>(null);
  if (entry.mark_url && /^\/catalog-marks\/[a-f0-9]{64}\.png$/.test(entry.mark_url)
      && entry.mark_url !== failed) {
    return (
      // The instance serves its own PNGs without a Next image proxy.
      // eslint-disable-next-line @next/next/no-img-element
      <img className={styles.mark} src={apiClient.urlFor(entry.mark_url)} alt=""
        width={40} height={40} onError={() => setFailed(entry.mark_url!)} />
    );
  }
  return <span aria-hidden="true" className={`${styles.initial} ${color}`}>
    {Array.from(entry.name)[0]?.toLocaleUpperCase()}
  </span>;
}

export function CatalogPicker(props: CatalogPickerProps) {
  const { kind, initial = [], hideHeading, onBusyChange } = props;
  const guessed = props.kind === 'brand' ? props.guessed : undefined;
  const inputId = useId();
  const headingId = useId();
  const [more, setMore] = useState(false);
  const [typed, setTyped] = useState('');
  const directory = useCatalogDirectory(kind);
  const recents = useCatalogRecents(kind);
  const create = useCreateCatalogEntry(kind);
  useEffect(() => { onBusyChange?.(create.isPending); }, [onBusyChange, create.isPending]);

  const entries = new Map([...initial, ...(recents.data ?? []), ...(directory.data ?? [])]
    .map((item) => [item.id, item]));
  const alphabetic = [...entries.values()].sort((a, b) => a.name.localeCompare(b.name));
  const byName = new Map(alphabetic.map((item) => [item.name.toLowerCase(), item]));
  const featured = [...new Set([
    guessed?.id,
    ...(recents.data ?? []).map((item) => item.id),
    ...starterNames[kind].map((name) => byName.get(name.toLowerCase())?.id),
    ...alphabetic.map((item) => item.id),
  ].filter((id): id is number => id !== undefined))].slice(0, 8);
  const selected = props.kind === 'store'
    ? props.value : props.value === null ? [] : [props.value];
  const term = typed.trim();
  const exact = byName.get(term.toLowerCase());
  const matches = alphabetic.filter((item) => item.name.toLowerCase().includes(term.toLowerCase()));

  function toggle(id: number) {
    if (props.kind === 'brand') props.onChange(id);
    else props.onChange(selected.includes(id) ? selected.filter((value) => value !== id) : [...selected, id]);
  }

  function chooseTyped() {
    if (!term) return;
    if (exact) {
      if (!selected.includes(exact.id)) toggle(exact.id);
      setTyped('');
      return;
    }
    create.mutate(term, { onSuccess: (entry) => {
      if (!selected.includes(entry.id)) toggle(entry.id);
      setTyped('');
    } });
  }

  function tile(entry: CatalogEntry, index: number) {
    const active = selected.includes(entry.id);
    const suggested = entry.id === guessed?.id;
    return (
      <button key={entry.id} type="button" className={styles.tile}
        aria-label={suggested ? `${entry.name} from the name` : entry.name}
        aria-pressed={active} disabled={create.isPending} onClick={() => toggle(entry.id)}>
        {active && <span className={styles.tick} aria-hidden="true">✓</span>}
        <EntryMark entry={entry} color={colors[index % colors.length]} />
        <span>{entry.name}</span>
        {suggested && <span className={styles.hint}>from the name</span>}
      </button>
    );
  }

  const other = (
    <div className={styles.other}>
      <label htmlFor={inputId}>{more ? `Search ${kind}s` : 'Other'}</label>
      <input id={inputId} type={more ? 'search' : 'text'} maxLength={255}
        placeholder={`Type a ${kind}`} disabled={create.isPending} value={typed} onChange={(event) => setTyped(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault();
            if (term && !create.isPending) chooseTyped();
          }
        }} />
      {term && !(more && exact) && (
        <button type="button" className={styles.add} disabled={create.isPending} onClick={chooseTyped}>
          {exact ? `Select "${exact.name}"` : `Add "${term}"`}
        </button>
      )}
      {create.isError && <p role="alert">{create.error.message}</p>}
    </div>
  );

  return (
    <section className={styles.picker} aria-labelledby={headingId}>
      <h3 id={headingId} className={hideHeading ? "sr-only" : undefined}>{kind === 'store' ? 'Where is it from?' : 'What brand?'}</h3>
      {directory.isPending && <p role="status">Loading {kind}s…</p>}
      {directory.isError && <p role="alert">Couldn’t load {kind}s. <button type="button"
        onClick={() => directory.refetch()}>Retry</button></p>}
      {more ? (
        <>
          <button type="button" className={styles.back} onClick={() => { setMore(false); setTyped(''); }}>
            Back to {kind}s
          </button>
          {other}
          {term && matches.length === 0 && <p role="status">No matching {kind}s</p>}
          <h4>A to Z</h4>
          <div className={styles.grid}>{(matches.length ? matches : alphabetic).map(tile)}</div>
        </>
      ) : (
        <>
          <div className={styles.grid}>
            {featured.map((id, i) => tile(entries.get(id)!, i))}
            <button type="button" className={styles.tile} aria-label={`More ${kind}s`}
              onClick={() => { setMore(true); setTyped(''); }}>
              <span className={styles.symbol} aria-hidden="true">···</span>More
            </button>
            {other}
          </div>
          {selected.some((id) => !featured.includes(id) && entries.has(id)) && (
            <div className={styles.grid} aria-label={`Selected ${kind}s`}>
              {selected.filter((id) => !featured.includes(id) && entries.has(id))
                .map((id, i) => tile(entries.get(id)!, i))}
            </div>
          )}
        </>
      )}
      {props.kind === 'brand' && (
        <div className={styles.grid}>
          <button type="button" className={styles.tile} disabled={create.isPending} aria-pressed={props.value === null}
            onClick={() => props.onChange(null)}>
            {props.value === null && <span className={styles.tick} aria-hidden="true">✓</span>}
            <span className={styles.symbol} aria-hidden="true">×</span>No brand
          </button>
        </div>
      )}
    </section>
  );
}
