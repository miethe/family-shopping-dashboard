"use client";

import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { GiftImage } from "@/components/common/GiftImage";
import { useGiftingMutation } from "@/hooks/useGifting";
import { giftingApi } from "@/lib/api/gifting";
import type { MatchReceipt, RollCallData, RollCallPerson, UnmatchedIdea } from "@/lib/api/gifting";
import { money, QueryState } from "./shared";
import { OccurrenceHeader } from "./OccurrenceHeader";
import { RecipientAvatar } from "./RecipientAvatar";
import { firstName, recipientColor } from "./recipients";
import { coverage, distinctIdeas } from "./roll-call";
import styles from "./roll-call.module.css";
import { AgentIntake } from "./AgentIntake";

const colors = ["butter", "mint", "pink", "lavender", "blue"];
const dragType = "application/x-confetti-idea";
const wide = () => window.matchMedia?.("(min-width: 1280px)").matches;

const sectionOrder = ["kids", "us", "extended family"];
const sectionRank = (name: string) => {
  const index = sectionOrder.indexOf(name.toLowerCase());
  return index === -1 ? sectionOrder.length : index;
};

function groupRows(people: RollCallPerson[]) {
  const groups = new Map<string, RollCallPerson[]>();
  for (const person of people) {
    const group = person.group ?? "";
    const rows = groups.get(group) ?? [];
    rows.push(person);
    groups.set(group, rows);
  }
  const sections = [...groups].sort(([a], [b]) => {
    if (!a || !b) return a ? -1 : b ? 1 : 0;
    return sectionRank(a) - sectionRank(b) || a.localeCompare(b);
  });
  return sections;
}

function Pips({ person, dots, overflow }: {
  person: RollCallPerson;
  dots: ReturnType<typeof coverage>["dots"];
  overflow: number;
}) {
  const summary = `${person.bought} bought, ${person.ideas} ideas, target ${person.target}`;
  const compactOverflow = person.target - 5;
  return <span className={styles.pips} role="img" aria-label={summary} title={summary}>
    {dots.map((kind, index) => <i key={index} data-kind={kind} />)}
    {compactOverflow > 0 && <small className={styles.compactOverflow} aria-hidden="true">+{compactOverflow}</small>}
    {overflow > 0 && <small className={styles.wideOverflow} aria-hidden="true">+{overflow}</small>}
  </span>;
}

function DotLegend() {
  return <div className={styles.legend} role="group" aria-label="Gift progress legend">
    <span><i data-kind="bought" />Bought or wrapped</span>
    <span><i data-kind="idea" />Idea chosen</span>
    <span><i data-kind="needed" />Still open</span>
  </div>;
}

function IdeaArt({ idea }: { idea: UnmatchedIdea }) {
  return (
    <span className={styles.ideaArt} style={{ "--sticker": `var(--${colors[idea.id % colors.length]})` } as CSSProperties} aria-hidden="true">
      <GiftImage src={idea.image_url} alt="" status="idea" sizes="(min-width: 1280px) 220px, 120px" />
    </span>
  );
}

function RollCall({ id, data }: { id: number; data: RollCallData }) {
  const [selectedId, setSelectedId] = useState<number>();
  const heading = useRef<HTMLHeadingElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [dragging, setDragging] = useState<number>();
  const [dropTarget, setDropTarget] = useState<number>();
  const [receipt, setReceipt] = useState<MatchReceipt & { message: string }>();
  const match = useGiftingMutation(({ idea, person }: { idea: UnmatchedIdea; person: RollCallPerson }) =>
    giftingApi.match(id, idea.id, person.person_id));
  const undo = useGiftingMutation((match: MatchReceipt) => giftingApi.undoMatch(id, match));
  const selected = data.ideas.find(idea => idea.id === selectedId);
  const matching = Boolean(selected || dragging);
  useEffect(() => {
    if (selectedId !== undefined) heading.current?.focus();
  }, [selectedId]);
  const plan = useGiftingMutation(() => giftingApi.planEveryone(id));
  const add = useGiftingMutation((person: RollCallPerson) =>
    giftingApi.allowance(id, person.person_id, { start_planning: true }));
  const busy = undo.isPending || match.isPending || plan.isPending || add.isPending;
  const remaining = data.people.filter(person => person.remaining > 0).length;
  const ideaCount = data.ideas.length;
  const ideaNoun = ideaCount === 1 ? "idea" : "ideas";
  const suggestions = data.suggested_people ?? [];
  const canMatch = !data.closed && (remaining > 0 || suggestions.length > 0);
  const suggested = data.roster === "suggested";
  const sections = groupRows(data.people).map(([name, people]) => ({ name, people, unplanned: false }));
  if (suggestions.length) sections.push({ name: "Not planned yet", people: suggestions, unplanned: true });
  const names = new Map<string, number>();
  for (const person of [...data.people, ...suggestions]) {
    const name = firstName(person.person_name).toLowerCase();
    names.set(name, (names.get(name) ?? 0) + 1);
  }
  const ideas = distinctIdeas(data.ideas);
  const shown = expanded ? ideas : ideas.slice(0, 4);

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
      <OccurrenceHeader id={id} name={data.name} date={data.date} view="who" />
      <div className={styles.heading}>
        <div className={styles.summary}>
          <h1>Who needs gifts?</h1>
          {data.people.length > 0 && <p><strong>{remaining} {remaining === 1 ? "person still needs gifts" : "people still need gifts"}</strong> · {data.people.length - remaining} done</p>}
        </div>
        <p className={styles.note}>not counting surprises for you</p>
      </div>
      <Button asChild variant="outline" className="mb-3 min-h-[44px]">
        <Link href={{ pathname: '/chat', query: { event: id } }}>Chat with Confetti</Link>
      </Button>
      <Button asChild variant="outline" className="mb-3 ml-2 min-h-[44px]">
        <Link href={{ pathname: '/events/import', query: { event: id } }}>Bulk import a list</Link>
      </Button>
      <AgentIntake id={id} data={data} />
      <div className={styles.layout}>
        <section className={styles.roll} aria-labelledby="roll-call-people">
          <div className={styles.rollHeading} data-matching={matching}>
            <h2 id="roll-call-people" ref={heading} tabIndex={-1}>{matching ? "Who is it for?" : suggested ? "Gift roll call" : "Who still needs something"}</h2>
            {suggestions.length > 0 && <Button type="button" disabled={busy || data.closed} onClick={() => plan.mutate(undefined)}>
              {plan.isPending ? "Adding…" : suggested ? "Plan for everyone" : "Add the rest"}
            </Button>}
          </div>
          {plan.error && <p role="alert" className={styles.error}>{plan.error.message}</p>}
          {add.error && <p role="alert" className={styles.error}>{add.error.message}</p>}
          {sections.map(({ name, people, unplanned }) => <div className={styles.group}
              key={unplanned ? "unplanned" : `group:${name}`} data-unplanned={unplanned}>
            <h3>{name || "Everyone else"}</h3>
            <ul aria-label={name || "Everyone else"}>{people.map(person => {
              const { dots, overflow, label, remaining } = coverage(person);
              const eligible = matching && remaining > 0 && canMatch;
              const short = firstName(person.person_name);
              const personName = (names.get(short.toLowerCase()) ?? 0) > 1 ? person.person_name : short;
              const contents = <>
                <span className={styles.personName} style={recipientColor(person.person_id)}>
                  <RecipientAvatar person={person} />
                  <strong>{personName}</strong>
                </span>
                <Pips person={person} dots={dots} overflow={overflow} />
                <span className={styles.state} data-done={remaining === 0}>{unplanned ? "Add" : label}</span>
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
                    : unplanned && !matching && !data.closed
                      ? <button type="button" className={styles.row} disabled={busy}
                          onClick={() => add.mutate(person)}>{contents}</button>
                      : <div className={styles.row}>{contents}</div>}
                </li>
              );
            })}</ul>
          </div>)}
          {data.people.length > 0 && <DotLegend />}
          {sections.length === 0 && <div className={styles.empty}>
            {suggested
              ? <Button asChild><Link href="/people/new">Add people</Link></Button>
              : <Button asChild variant="outline"><Link href={`/events/${id}`}>Open Plan</Link></Button>}
          </div>}
        </section>
        <aside className={styles.dock} aria-label="Ideas and matching">
          <section className={styles.tray} data-selected={Boolean(selected)} data-expanded={expanded}>
            <div className={styles.trayHeading}>
              <h2>
                <span className={styles.trayTitle}>{ideaCount} {ideaNoun} with no one</span>
                <span className={styles.trayTitleCompact}>{ideaCount} unplaced {ideaNoun}</span>
              </h2>
              {ideas.length > 0 && !selected && <button type="button" className={styles.expand}
                  aria-expanded={expanded} aria-controls="ideas-list"
                  onClick={() => setExpanded(!expanded)} aria-label={expanded ? "Collapse ideas" : "Expand ideas"}>
                <span className="material-symbols-outlined" aria-hidden="true">{expanded ? "expand_less" : "expand_more"}</span>
              </button>}
            </div>
            {expanded && !selected && <p className={styles.dragHint}>{canMatch ? "Choose an idea, then choose a person." : data.closed ? "Reopen the event to match ideas." : "Everyone is covered."}</p>}
            {selected && <div className={styles.selection}>
              <IdeaArt idea={selected} />
              <div><strong>{selected.name}</strong>{selected.price != null && <span>{money(selected.price)}</span>}</div>
              <button type="button" disabled={busy} aria-label="Cancel matching" onClick={() => { setSelectedId(undefined); match.reset(); }}>×</button>
            </div>}
            {!selected && shown.length > 0 && <ul className={styles.ideas} id="ideas-list">
              {shown.map(({ idea, count }) => (
                <li key={idea.id}>
                  <button type="button" aria-label={`Match ${idea.name}${count > 1 ? `, ${count} copies` : ""}`} aria-pressed={selectedId === idea.id}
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
                    {count > 1 && <span className={styles.badge}>×{count}</span>}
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
