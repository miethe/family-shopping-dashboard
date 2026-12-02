"use client";

import { useState, useSyncExternalStore } from "react";
import type { CSSProperties } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { GiftImage } from "@/components/common/GiftImage";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { StickerAvatar } from "@/components/ui/sticker-avatar";
import { giftingApi } from "@/lib/api/gifting";
import type { ClosetData, ClosetGift, ClosetShelf, ClosetState } from "@/lib/api/gifting";
import { dateLabel, money, QueryState, StoreLink } from "./shared";
import styles from "./closet.module.css";

const stateInfo = {
  idea: { label: "Idea", icon: "lightbulb" },
  to_buy: { label: "To buy", icon: "shopping_cart" },
  bought: { label: "Bought", icon: "check" },
  wrapped: { label: "Wrapped", icon: "redeem" },
  given: { label: "Given", icon: "check" },
} satisfies Record<ClosetState, unknown>;

const shelfFilters = ["to_buy", "bought", "wrapped"] as const;
const colors = ["pink", "mint", "butter", "lavender", "blue"] as const;
const ownNote = "Surprises for you stay hidden.";
function Icon({ name, className }: { name: string; className?: string }) {
  return <span aria-hidden="true" className={`material-symbols-outlined ${className ?? ""}`}>{name}</span>;
}

const desktopQuery = "(min-width: 1280px)";

function subscribeToDesktop(onChange: () => void) {
  const query = window.matchMedia?.(desktopQuery);
  query?.addEventListener("change", onChange);
  return () => query?.removeEventListener("change", onChange);
}

function shelfColor(person: ClosetShelf): CSSProperties {
  return { "--recipient": `var(--${colors[person.person_id % colors.length]})` } as CSSProperties;
}

function totals(gifts: ClosetGift[]) {
  const count = gifts.reduce((sum, gift) => sum + gift.quantity, 0);
  const cents = gifts.reduce((sum, gift) => sum + Math.round(Number(gift.price) * 100) * gift.quantity, 0);
  return `${count} ${count === 1 ? "gift" : "gifts"} · ${money(cents / 100)}`;
}

function price(gift: ClosetGift) {
  return gift.price == null ? "Price unknown" : money(gift.price);
}

function Artwork({ gift, photo = false }: { gift: ClosetGift; photo?: boolean }) {
  const parcel = gift.state === "wrapped" || gift.state === "given";
  const showPhoto = photo || (!parcel && gift.state !== "idea");
  return <div className={styles.art} data-state={gift.state} data-photo={photo} aria-hidden="true">
    {showPhoto && <GiftImage key={gift.id} src={gift.image_url} alt="" fill sizes="(max-width: 600px) 45vw, 320px" className={styles.photo} />}
    {!showPhoto && parcel && <span className={styles.parcel}><Icon name="redeem" /><span className={styles.tag}>{gift.state === "given" && <Icon name="check" />}</span></span>}
    {!showPhoto && gift.state === "idea" && <Icon name="lightbulb" className={styles.bulb} />}
    {!photo && gift.state === "to_buy" && <span className={styles.cart}><Icon name="shopping_cart" /></span>}
  </div>;
}

function StateStrip({ state }: { state: ClosetState }) {
  const { label, icon } = stateInfo[state];
  return <span className={styles.strip} data-state={state}><Icon name={icon} /> {label}</span>;
}

function PersonTag({ person }: { person: ClosetShelf }) {
  return <div className={styles.personTag} style={shelfColor(person)}>
    <StickerAvatar name={person.person_name} photo={person.photo_url ?? undefined} />
    <span>{person.person_name}</span>
  </div>;
}

function PresentDetail({ gift, person }: { gift: ClosetGift; person: ClosetShelf }) {
  return <div className={styles.detailContent} style={shelfColor(person)}>
    <Artwork gift={gift} />
    <h3>{gift.name}</h3>
    <div className={styles.meta}><PersonTag person={person} /><span>{price(gift)}</span></div>
    <StateStrip state={gift.state} />
    {gift.quantity > 1 && <p>Quantity {gift.quantity}</p>}
    <StoreLink url={gift.url} />
  </div>;
}

export function ClosetContents({ data }: { data: ClosetData }) {
  const [view, setView] = useState<"shelves" | "grid">("shelves");
  const [state, setState] = useState<ClosetState | "all">("all");
  const [personId, setPersonId] = useState("all");
  const [selectedId, setSelectedId] = useState<number>();
  const desktop = useSyncExternalStore(subscribeToDesktop, () => window.matchMedia?.(desktopQuery)?.matches ?? false, () => false);
  const shelves = data.shelves
    .filter(person => view === "shelves" || personId === "all" || String(person.person_id) === personId)
    .map(person => ({ ...person, gifts: person.gifts.filter(gift => state === "all" || gift.state === state) }));
  const presents = shelves.flatMap(person => person.gifts.map(gift => ({ person, gift })));
  const selected = presents.find(({ gift }) => gift.id === selectedId);
  const onlyOwn = personId !== "all" && shelves.some(person => person.is_own) && view === "grid";
  const otherShelves = shelves.filter(person => !person.is_own);

  function changeView(next: typeof view) {
    setView(next);
    setSelectedId(undefined);
    if (next === "shelves" && state !== "all" && !shelfFilters.some(filter => filter === state)) {
      setState("all");
    }
  }

  return <>
    <header className={styles.heading}>
      <p>{data.name} <span>{dateLabel(data.date)}</span></p>
      <h1>Present Closet</h1>
      {!!otherShelves.length && <strong>{totals(otherShelves.flatMap(person => person.gifts))}</strong>}
      {onlyOwn && <p>{ownNote}</p>}
    </header>
    <div className={styles.toolbar}>
      {view === "shelves" ? <div className={styles.chips} aria-label="Filter shelves by state" role="group">
        {(["all", ...shelfFilters] as const).map(filter => <button
          className={styles.chip} key={filter} type="button" aria-pressed={filter === state}
          onClick={() => { setState(filter); setSelectedId(undefined); }}
        >{filter === "all" ? "All" : stateInfo[filter].label}</button>)}
      </div> : <div className={styles.chips}>
        <label className={styles.select}>People
          <select value={personId} onChange={event => { setPersonId(event.target.value); setSelectedId(undefined); }}>
            <option value="all">Everyone</option>
            {data.shelves.map(person => <option key={person.person_id} value={person.person_id}>{person.person_name}</option>)}
          </select>
        </label>
        <label className={styles.select}>State
          <select value={state} onChange={event => { setState(event.target.value as ClosetState | "all"); setSelectedId(undefined); }}>
            <option value="all">All states</option>
            {(Object.keys(stateInfo) as ClosetState[]).map(value => <option key={value} value={value}>{stateInfo[value].label}</option>)}
          </select>
        </label>
      </div>}
      <div className={styles.toggle} role="group" aria-label="Closet view">
        <button type="button" aria-label="Shelves" aria-pressed={view === "shelves"} onClick={() => changeView("shelves")}><Icon name="view_list" /></button>
        <button type="button" aria-label="Photo grid" aria-pressed={view === "grid"} onClick={() => changeView("grid")}><Icon name="grid_view" /></button>
      </div>
    </div>
    <div className={styles.layout}>
      {view === "shelves" ? <div className={styles.shelves}>
        {shelves.filter(person => state === "all" || person.is_own || person.gifts.length > 0).map(person => <section
          key={person.person_id} className={styles.shelf} style={shelfColor(person)} aria-label={`${person.person_name}’s shelf`}
        >
          <div className={styles.shelfHeader}>
            <div className={styles.shelfPerson}><StickerAvatar name={person.person_name} photo={person.photo_url ?? undefined} /><h2>{person.person_name}</h2></div>
            <p>{person.is_own ? ownNote : totals(person.gifts)}</p>
          </div>
          {!!person.gifts.length && <div className={styles.presents}>{person.gifts.map(gift =>
            <button key={gift.id} type="button" className={styles.present} aria-pressed={gift.id === selectedId}
              onClick={() => setSelectedId(gift.id)}>
              <Artwork gift={gift} />
              <span className={styles.shelfLine} />
              <strong>{gift.name}{gift.quantity > 1 && ` × ${gift.quantity}`}</strong>
              <span className={styles.price}>{price(gift)}</span>
              <span className="sr-only">{stateInfo[gift.state].label}</span>
            </button>)}</div>}
        </section>)}
        {!shelves.length && <p>No recipients yet.</p>}
        {state !== "all" && !presents.length && <p>No presents match this filter.</p>}
      </div> : <div className={styles.grid}>
        {presents.map(({ person, gift }) => <button key={gift.id} className={styles.gridCard} type="button"
          style={shelfColor(person)} aria-pressed={gift.id === selectedId} onClick={() => setSelectedId(gift.id)}>
          <Artwork gift={gift} photo />
          <strong>{gift.name}{gift.quantity > 1 && ` × ${gift.quantity}`}</strong>
          <div className={styles.meta}><PersonTag person={person} /><span>{price(gift)}</span></div>
          <StateStrip state={gift.state} />
        </button>)}
        {!presents.length && !onlyOwn && <p>No presents match this view.</p>}
      </div>}
      {desktop && <aside className={styles.detail} aria-label="Present details">
        <div className={styles.detailHeader}><h2>Selected present</h2>
          {selected && <button type="button" aria-label="Close present details" onClick={() => setSelectedId(undefined)}><Icon name="close" /></button>}
        </div>
        {selected ? <PresentDetail {...selected} /> : <p>Select a present to see its details.</p>}
      </aside>}
    </div>
    {!desktop && <Dialog open={!!selected} onOpenChange={open => { if (!open) setSelectedId(undefined); }}>
      <DialogContent className={styles.dialog} aria-describedby={undefined}>
        <DialogTitle>Selected present</DialogTitle>
        {selected && <PresentDetail {...selected} />}
      </DialogContent>
    </Dialog>}
  </>;
}

export function PresentCloset({ id }: { id: number }) {
  const valid = Number.isSafeInteger(id) && id > 0;
  const query = useQuery({
    queryKey: ["gifting", "closet", id],
    queryFn: () => giftingApi.closet(id),
    enabled: valid,
    staleTime: 0,
  });
  return <div className={styles.page}>
    <Link className={styles.back} href={valid ? `/events/${id}` : "/events"}>← {valid ? "Event plan" : "Events"}</Link>
    {valid && <Link className={styles.back} style={{ marginInlineStart: 16 }} href={`/events/${id}/who`}>Who needs gifts?</Link>}
    {!valid && <p role="alert">Event plan unavailable.</p>}
    {valid && <QueryState loading={query.isLoading} error={query.error} retry={() => query.refetch()} />}
    {query.data && !query.error && <ClosetContents key={id} data={query.data} />}
  </div>;
}
