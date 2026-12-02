"use client";

import { useState } from "react";
import type { CSSProperties } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { GiftImage } from "@/components/common/GiftImage";
import { StickerAvatar } from "@/components/ui/sticker-avatar";
import { useGiftingMutation } from "@/hooks/useGifting";
import { giftingApi } from "@/lib/api/gifting";
import type { MatchReceipt, RollCallData, RollCallPerson, UnmatchedIdea } from "@/lib/api/gifting";
import { dateLabel, money, QueryState } from "./shared";
import styles from "./roll-call.module.css";

const colors = ["butter", "mint", "pink", "lavender", "blue"];
const dragType = "application/x-confetti-idea";
const wide = () => window.matchMedia?.("(min-width: 1280px)").matches;

function Pips({ person }: { person: RollCallPerson }) {
  // Full counts remain available to assistive tech and through the pip tooltip.
  const slots = Math.max(person.bought, person.target);
  const rings = Math.min(person.remaining, person.ideas);
  const summary = `${person.bought} bought, ${person.ideas} ideas, target ${person.target}`;
  return (
    <span className={styles.pips} role="img" aria-label={summary} title={summary}>
      {Array.from({ length: Math.min(slots, 8) }, (_, i) => (
        <i key={i} data-kind={i < person.bought ? "bought" : i < person.bought + rings ? "idea" : "needed"} />
      ))}
      {slots > 8 && <small aria-hidden="true">+{slots - 8}</small>}
    </span>
  );
}

function IdeaArt({ idea }: { idea: UnmatchedIdea }) {
  return (
    <span className={styles.ideaArt} style={{ "--sticker": `var(--${colors[idea.id % colors.length]})` } as CSSProperties} aria-hidden="true">
      {idea.image_url ? <GiftImage src={idea.image_url} alt="" fill sizes="(min-width: 1280px) 220px, 120px" />
        : <span className={styles.ideaInitial}>{idea.name.trim().charAt(0).toUpperCase()}</span>}
    </span>
  );
}

function RollCall({ id, data }: { id: number; data: RollCallData }) {
  const [selectedId, setSelectedId] = useState<number>();
  const [expanded, setExpanded] = useState(false);
  const [dragging, setDragging] = useState<number>();
  const [dropTarget, setDropTarget] = useState<number>();
  const [receipt, setReceipt] = useState<MatchReceipt & { message: string }>();
  const match = useGiftingMutation(({ idea, person }: { idea: UnmatchedIdea; person: RollCallPerson }) =>
    giftingApi.match(id, idea.id, person.person_id));
  const undo = useGiftingMutation((match: MatchReceipt) => giftingApi.undoMatch(id, match));
  const selected = data.ideas.find(idea => idea.id === selectedId);
  const matching = Boolean(selected || dragging);
  const busy = undo.isPending || match.isPending;
  const remaining = data.people.filter(person => person.remaining > 0).length;
  const trayTitle = `${data.ideas.length} ${data.ideas.length === 1 ? "idea" : "ideas"} with no one`;
  const canMatch = !data.closed && remaining > 0;

  async function assign(idea: UnmatchedIdea, person: RollCallPerson) {
    if (!canMatch || person.remaining === 0 || busy) return;
    undo.reset();
    try {
      const result = await match.mutateAsync({ idea, person });
      setReceipt({ ...result, message: `${idea.name} matched to ${person.person_name}.` });
      setSelectedId(undefined);
      setExpanded(false);
    } catch {
      // Keep the selection so the action can be retried.
    }
  }

  return (
    <>
      <header className={styles.heading}>
        <p className={styles.event}><strong>{data.name}</strong><time dateTime={data.date}>{dateLabel(data.date)}</time></p>
        <div className={styles.stripe} aria-hidden="true" />
        <nav className={styles.tabs} aria-label="Event views">
          <Link href={`/events/${id}`}>Plan</Link>
          <Link href={`/events/${id}/who`} aria-current="page">Who</Link>
          <Link href={`/events/${id}/closet`}>Closet</Link>
          <Link href={`/events/${id}/groups`}>Groups</Link>
        </nav>
        <h1>Who needs gifts?</h1>
        <p><strong>{remaining} {remaining === 1 ? "person still needs a gift" : "people still need gifts"}</strong> · {data.people.length - remaining} done</p>
        <p className={styles.note}>Surprises for you stay hidden.</p>
      </header>
      <div className={styles.layout}>
        <section className={styles.roll} aria-labelledby="roll-call-people">
          <h2 id="roll-call-people" data-matching={matching}>{matching ? "Who is it for?" : "Gift roll call"}</h2>
          <ul>
            {data.people.map(person => {
              const eligible = matching && person.remaining > 0 && canMatch;
              const state = person.remaining === 0 ? "Done" : person.bought || person.ideas ? `${person.remaining} to go` : "Nothing yet";
              const contents = <>
                <span className={styles.personName} style={{ "--sticker": `var(--${colors[person.person_id % colors.length]})` } as CSSProperties}>
                  <StickerAvatar name={person.person_name} photo={person.photo_url ?? undefined} />
                  <strong>{person.person_name}</strong>
                </span>
                <Pips person={person} />
                <span className={styles.state} data-done={person.remaining === 0}>{state}</span>
              </>;
              return (
                <li key={person.person_id}
                    data-over={dropTarget === person.person_id}
                    data-muted={matching && !eligible}
                    onDragOver={event => {
                      if (!dragging || !eligible || busy || !event.dataTransfer.types.includes(dragType)) return;
                      event.preventDefault();
                      event.dataTransfer.dropEffect = "move";
                      setDropTarget(person.person_id);
                    }}
                    onDragLeave={event => {
                      if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
                      setDropTarget(previous => previous === person.person_id ? undefined : previous);
                    }}
                    onDrop={event => {
                      if (!dragging || !eligible || busy) return;
                      event.preventDefault();
                      const idea = data.ideas.find(item => item.id === dragging && String(item.id) === event.dataTransfer.getData(dragType));
                      setDragging(undefined);
                      setDropTarget(undefined);
                      if (idea) void assign(idea, person);
                    }}>
                  {eligible
                    ? <button type="button" className={styles.row} disabled={!selected || busy}
                        onClick={() => { if (selected) void assign(selected, person); }}>{contents}</button>
                    : <div className={styles.row}>{contents}</div>}
                </li>
              );
            })}
          </ul>
          {!data.people.length && <p className={styles.empty}>Add recipients in the event plan to start your roll call.</p>}
        </section>
        <aside className={styles.dock} aria-label="Ideas and matching">
          <section className={styles.tray} data-selected={Boolean(selected)} data-expanded={expanded}
              data-compact={canMatch && !selected && !expanded && data.ideas.length > 0}>
            <div className={styles.trayHeading}>
              <h2>{trayTitle}</h2>
              {data.ideas.length > 0 && !selected && <button type="button" className={styles.expand}
                  aria-expanded={expanded} aria-controls="ideas-list"
                  onClick={() => setExpanded(!expanded)} aria-label={expanded ? "Collapse ideas" : "Expand ideas"}>
                <span aria-hidden="true">{expanded ? "⌄" : "⌃"}</span>
              </button>}
            </div>
            <p className={styles.dragHint} data-disabled={!canMatch}>{canMatch ? "Drag an idea onto a person, or click to match." : data.closed ? "Reopen the event plan to match ideas." : "Everyone is covered."}</p>
            {selected && <div className={styles.selection}>
              <IdeaArt idea={selected} />
              <div><strong>{selected.name}</strong>{selected.price != null && <span>{money(selected.price)}</span>}</div>
              <button type="button" disabled={busy} aria-label="Cancel matching" onClick={() => { setSelectedId(undefined); match.reset(); }}>×</button>
            </div>}
            {data.ideas.length > 0 && <ul className={styles.ideas} id="ideas-list">
              {data.ideas.map(idea => (
                <li key={idea.id}>
                  <button type="button" aria-label={`Match ${idea.name}`} aria-pressed={selectedId === idea.id}
                    disabled={busy || !canMatch} draggable={canMatch && !busy}
                    onClick={() => { match.reset(); setSelectedId(selectedId === idea.id ? undefined : idea.id); }}
                    onDragStart={event => {
                      if (!wide()) { event.preventDefault(); return; }
                      event.dataTransfer.effectAllowed = "move";
                      event.dataTransfer.setData(dragType, String(idea.id));
                      setDragging(idea.id);
                      setSelectedId(undefined);
                      match.reset();
                    }}
                    onDragEnd={() => { setDragging(undefined); setDropTarget(undefined); }}>
                    <IdeaArt idea={idea} />
                    <span className={styles.ideaDetails}><strong>{idea.name}</strong>{idea.price != null && <span>{money(idea.price)}</span>}</span>
                  </button>
                </li>
              ))}
            </ul>}
            {match.error && <p role="alert" className={styles.error}>{match.error.message}</p>}
          </section>
          {receipt && <div className={styles.toast}>
            <p role="status">{receipt.message}</p>
            <button type="button" disabled={busy || data.closed} onClick={async () => {
              try {
                await undo.mutateAsync(receipt);
                setReceipt(undefined);
              } catch {
                // Keep Undo available on a transient failure.
              }
            }}>Undo</button>
            <button type="button" disabled={busy} aria-label="Dismiss notification" onClick={() => { setReceipt(undefined); undo.reset(); }}>×</button>
          </div>}
          {undo.error && <p role="alert" className={styles.error}>{undo.error.message}</p>}
        </aside>
      </div>
    </>
  );
}

export function WhoNeedsGifts({ id }: { id: number }) {
  const valid = Number.isSafeInteger(id) && id > 0;
  const query = useQuery({
    queryKey: ["gifting", "roll-call", id],
    queryFn: () => giftingApi.rollCall(id),
    enabled: valid,
    staleTime: 0,
  });
  return (
    <div className={styles.page}>
      {!valid && <p role="alert">Event plan unavailable.</p>}
      {valid && <QueryState loading={query.isLoading} error={query.error} retry={() => query.refetch()} />}
      {query.data && !query.error && <RollCall key={id} id={id} data={query.data} />}
    </div>
  );
}
