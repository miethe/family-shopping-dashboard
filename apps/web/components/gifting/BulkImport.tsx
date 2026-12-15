"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { useGiftingMutation, useOccurrences } from "@/hooks/useGifting";
import { giftingApi } from "@/lib/api/gifting";
import type { ImportPreview, ImportReceipt } from "@/lib/api/gifting";
import { QueryState } from "./shared";
import {
  addGift, addRow, assignOrphan, choosePerson, discardOrphan, draftFromText, keepAsOne,
  mergeGifts, mergeRows, orphanToRow, removeGift, removeRows, renameRow, resolveHeading,
  restoreOrphan, selectAll, setGroup, setStatus, splitGift, splitRow, titleToRow, toRequest,
  toggleSelected, updateGift, validateDraft,
} from "./import-draft";
import type { Draft, DraftRow, PersonChoice, PersonOption } from "./import-draft";
import { giftStatuses } from "./import-parse";
import type { GiftState } from "./import-parse";
import styles from "./bulk-import.module.css";

// The closet's own words for a gift's state.
export const stateLabel: Record<GiftState, string> = {
  idea: "Idea",
  to_buy: "To buy",
  bought: "Bought",
  wrapped: "Wrapped",
  given: "Given",
};

function newRequestId() {
  const crypto = globalThis.crypto;
  if (crypto?.randomUUID) return crypto.randomUUID();
  const hex = () => Math.floor(Math.random() * 16).toString(16);
  return "xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx".replace(/x/g, hex);
}

const PERSON_PREFIX = "existing:";
function choiceValue(choice: PersonChoice) {
  if (choice.kind === "existing") return `${PERSON_PREFIX}${choice.personId}`;
  if (choice.kind === "new") return choice.allowDuplicate ? "new-duplicate" : "new";
  return "unset";
}
function choiceFrom(value: string): PersonChoice {
  if (value.startsWith(PERSON_PREFIX)) return { kind: "existing", personId: Number(value.slice(PERSON_PREFIX.length)) };
  if (value === "new-duplicate") return { kind: "new", allowDuplicate: true };
  if (value === "new") return { kind: "new", allowDuplicate: false };
  return { kind: "unset" };
}

function suggestionText(row: DraftRow) {
  const { confidence, candidates } = row.match;
  if (row.person.kind === "existing") {
    const person = candidates.find(item => `existing:${item.id}` === choiceValue(row.person));
    return confidence === "exact" ? "Matched an existing person." : person ? `Looks like ${person.name}.` : "Using an existing person.";
  }
  if (confidence === "ambiguous") return `More than one fits: ${candidates.map(item => item.name).join(", ")}.`;
  if (confidence === "none") return "No one with this name yet.";
  return "A person with this name exists.";
}

function GiftLine({ row, giftIndex, update }: { row: DraftRow; giftIndex: number; update: (change: (draft: Draft) => Draft) => void }) {
  const gift = row.gifts[giftIndex];
  return (
    <li className={styles.gift} data-notes={gift.notes.join(" ")}>
      <input
        aria-label={`Gift ${giftIndex + 1} for ${row.name || "this recipient"}`}
        value={gift.name}
        onChange={event => update(draft => updateGift(draft, row.id, gift.id, { name: event.target.value }))}
      />
      <input
        className={styles.small}
        inputMode="numeric"
        aria-label={`Quantity of ${gift.name || "gift"}`}
        value={gift.quantity}
        onChange={event => update(draft => updateGift(draft, row.id, gift.id, { quantity: event.target.value }))}
      />
      <input
        className={styles.small}
        inputMode="decimal"
        placeholder="$"
        aria-label={`Price of ${gift.name || "gift"}`}
        value={gift.price}
        onChange={event => update(draft => updateGift(draft, row.id, gift.id, { price: event.target.value }))}
      />
      <select
        aria-label={`Status of ${gift.name || "gift"}`}
        value={gift.status}
        onChange={event => update(draft => updateGift(draft, row.id, gift.id, { status: event.target.value as GiftState }))}
      >
        {giftStatuses.map(status => <option key={status} value={status}>{stateLabel[status]}</option>)}
      </select>
      <span className={styles.giftTools}>
        {gift.name.match(/\/|\band\b|&/i) && (
          <button type="button" onClick={() => update(draft => splitGift(draft, row.id, gift.id))}>Split</button>
        )}
        <button type="button" aria-label={`Remove ${gift.name || "gift"}`} onClick={() => update(draft => removeGift(draft, row.id, gift.id))}>×</button>
      </span>
      {gift.notes.includes("unsure") && <small>Marked with a question mark, so kept as an idea.</small>}
      {gift.notes.includes("needed") && <small>Marked as still needed.</small>}
      {gift.notes.includes("split-slash") && (
        <small>
          Written as a/b and split in two.{" "}
          {row.gifts.length > 1 && giftIndex < row.gifts.length - 1 && row.gifts[giftIndex + 1].notes.includes("split-slash") && (
            <button type="button" onClick={() => update(draft => mergeGifts(draft, row.id, [gift.id, row.gifts[giftIndex + 1].id]))}>
              They are alternatives: join
            </button>
          )}
        </small>
      )}
    </li>
  );
}

function RecipientRow({ row, people, update }: {
  row: DraftRow;
  people: PersonOption[];
  update: (change: (draft: Draft) => Draft) => void;
}) {
  const label = row.name.trim() || "new recipient";
  return (
    <li className={styles.recipient} data-selected={row.selected} data-decision={row.decision?.kind ?? ""}>
      <div className={styles.head}>
        <input type="checkbox" aria-label={`Select ${label}`} checked={row.selected}
          onChange={event => update(draft => toggleSelected(draft, row.id, event.target.checked))} />
        <input className={styles.name} aria-label="Recipient name" value={row.name}
          onChange={event => update(draft => renameRow(draft, row.id, event.target.value))} />
        <button type="button" className={styles.remove} aria-label={`Remove ${label}`}
          onClick={() => update(draft => removeRows(draft, [row.id]))}>Remove</button>
      </div>
      {row.decision?.kind === "and" && (
        <div className={styles.decision} role="group" aria-label={`Decide about ${label}`}>
          <p><strong>{row.decision.parts.join(" and ")}</strong> on one line. Two people, or one shared recipient?</p>
          <Button type="button" size="sm" onClick={() => update(draft => splitRow(draft, row.id))}>Two people</Button>
          <Button type="button" size="sm" variant="outline" onClick={() => update(draft => keepAsOne(draft, row.id))}>One shared recipient</Button>
        </div>
      )}
      {row.decision?.kind === "heading" && (
        <div className={styles.decision} role="group" aria-label={`Decide about ${label}`}>
          <p>
            <strong>{label}</strong> ends in a dash with {row.decision.followers.length} line{row.decision.followers.length === 1 ? "" : "s"} under it.
            A group heading for those lines, or a recipient itself?
          </p>
          <Button type="button" size="sm" onClick={() => update(draft => resolveHeading(draft, row.id, true))}>Group heading</Button>
          <Button type="button" size="sm" variant="outline" onClick={() => update(draft => resolveHeading(draft, row.id, false))}>A recipient</Button>
        </div>
      )}
      {row.check && <p className={styles.check}>{row.check}</p>}
      <div className={styles.personLine}>
        <label>
          <span>Person</span>
          <select value={choiceValue(row.person)} aria-label={`Person for ${label}`}
            onChange={event => update(draft => choosePerson(draft, row.id, choiceFrom(event.target.value)))}>
            {row.person.kind === "unset" && <option value="unset" disabled>Choose…</option>}
            <option value="new">Create a new person</option>
            {row.match.confidence !== "none" && <option value="new-duplicate">Create a second person with this name</option>}
            {row.match.candidates.length > 0 && <optgroup label="Suggested">
              {row.match.candidates.map(person => <option key={person.id} value={`${PERSON_PREFIX}${person.id}`}>Use {person.name}</option>)}
            </optgroup>}
            <optgroup label="Everyone">
              {people.map(person => <option key={person.id} value={`${PERSON_PREFIX}${person.id}`}>Use {person.name}</option>)}
            </optgroup>
          </select>
        </label>
        <p className={styles.hint} data-confidence={row.match.confidence}>{suggestionText(row)}</p>
        <label>
          <span>Group</span>
          <input list="import-groups" value={row.group} placeholder="No group" aria-label={`Group for ${label}`}
            onChange={event => update(draft => setGroup(draft, [row.id], event.target.value))} />
        </label>
      </div>
      <ul className={styles.gifts} aria-label={`Gifts for ${label}`}>
        {row.gifts.map((gift, index) => <GiftLine key={gift.id} row={row} giftIndex={index} update={update} />)}
      </ul>
      <div className={styles.rowFoot}>
        <button type="button" onClick={() => update(draft => addGift(draft, row.id))}>Add a gift</button>
        {row.gifts.length === 0 && <span className={styles.hint}>No gifts yet. They will still be added to the event.</span>}
      </div>
    </li>
  );
}

function Summary({ receipt, onAgain }: { receipt: ImportReceipt; onAgain: () => void }) {
  const { summary } = receipt;
  const id = summary.occurrence_id;
  return (
    <section className={styles.panel} aria-labelledby="import-done" data-testid="import-summary">
      <h2 id="import-done">{receipt.replayed ? "Already imported" : "Imported"} into {summary.occurrence_name}</h2>
      <ul className={styles.facts}>
        <li><strong>{summary.people_created}</strong> new {summary.people_created === 1 ? "person" : "people"}</li>
        <li><strong>{summary.people_matched}</strong> matched to existing</li>
        <li><strong>{summary.recipients_planned}</strong> added to the event as planned recipients</li>
        <li><strong>{summary.gifts_created}</strong> {summary.gifts_created === 1 ? "gift" : "gifts"} created</li>
        <li><strong>{summary.gifts_skipped}</strong> skipped as already recorded</li>
        {summary.groups_created.length > 0 && <li>Groups created: {summary.groups_created.join(", ")}</li>}
        {summary.groups_extended.length > 0 && <li>Groups extended: {summary.groups_extended.join(", ")}</li>}
      </ul>
      <table className={styles.table}>
        <thead><tr><th>Recipient</th><th>Person</th><th>Group</th><th>Gifts</th></tr></thead>
        <tbody>{summary.rows.map(row => (
          <tr key={row.key}>
            <td>{row.person_name}</td>
            <td>{row.person === "created" ? "Created" : "Matched"}</td>
            <td>{row.group ?? "—"}</td>
            <td>{row.gifts_created}{row.gifts_skipped > 0 && ` (+${row.gifts_skipped} skipped)`}</td>
          </tr>
        ))}</tbody>
      </table>
      {summary.skipped.length > 0 && <>
        <h3>Skipped</h3>
        <ul>{summary.skipped.map((skip, index) => <li key={index}>{skip.person_name}: {skip.gift_name}. {skip.reason}.</li>)}</ul>
      </>}
      <div className={styles.actions}>
        <Button asChild><Link href={`/events/${id}/who`}>Open the roll call</Link></Button>
        <Button asChild variant="outline"><Link href={`/events/${id}/groups`}>See groups</Link></Button>
        <Button type="button" variant="outline" onClick={onAgain}>Import another list</Button>
      </div>
    </section>
  );
}

export function BulkImport({ initialEvent }: { initialEvent?: number }) {
  const occurrences = useOccurrences();
  const [chosen, setChosen] = useState<number | undefined>(initialEvent);
  const [text, setText] = useState("");
  const [plainStatus, setPlainStatus] = useState<GiftState>("idea");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [receipt, setReceipt] = useState<ImportReceipt | null>(null);
  const [showIssues, setShowIssues] = useState(false);
  const [bulkGroup, setBulkGroup] = useState("");
  const [bulkStatus, setBulkStatus] = useState<GiftState>("bought");
  const requestId = useRef<string>(newRequestId());

  const rows = useMemo(() => occurrences.data ?? [], [occurrences.data]);
  useEffect(() => {
    if (chosen !== undefined || !rows.length) return;
    const open = rows.filter(row => !row.closed);
    const pick = open.find(row => /christmas/i.test(row.name) && row.date >= new Date().toISOString().slice(0, 10))
      ?? open.find(row => /christmas/i.test(row.name)) ?? open[0];
    if (pick) setChosen(pick.id);
  }, [rows, chosen]);
  const event = rows.find(row => row.id === chosen);

  const rollCall = useQuery({
    queryKey: ["gifting", "roll-call", chosen],
    queryFn: () => giftingApi.rollCall(chosen as number),
    enabled: chosen !== undefined,
    staleTime: 0,
  });
  const groupsQuery = useQuery({
    queryKey: ["gifting", "groups", chosen],
    queryFn: () => giftingApi.recipientGroups(chosen as number),
    enabled: chosen !== undefined,
    staleTime: 0,
  });
  const people: PersonOption[] = useMemo(
    () => [...(rollCall.data?.people ?? []), ...(rollCall.data?.suggested_people ?? [])]
      .map(person => ({ id: person.person_id, name: person.person_name }))
      .sort((a, b) => a.name.localeCompare(b.name)),
    [rollCall.data],
  );
  const groupNames = useMemo(() => (groupsQuery.data?.groups ?? []).map(group => group.name), [groupsQuery.data]);

  const checkMutation = useGiftingMutation((body: ReturnType<typeof toRequest>) => giftingApi.previewImport(body));
  const confirmMutation = useGiftingMutation((body: ReturnType<typeof toRequest>) => giftingApi.confirmImport(body));

  function update(change: (current: Draft) => Draft) {
    // Any edit makes the earlier check stale and the next submit a different request.
    setDraft(current => (current ? change(current) : current));
    setPreview(null);
    setShowIssues(false);
    checkMutation.reset();
    confirmMutation.reset();
    requestId.current = newRequestId();
  }

  function startReview() {
    if (!text.trim() || chosen === undefined) return;
    setDraft(draftFromText(text, people, plainStatus));
    setPreview(null);
    setReceipt(null);
    requestId.current = newRequestId();
    confirmMutation.reset();
    checkMutation.reset();
  }

  const issues = draft ? validateDraft(draft) : [];
  const selected = draft?.rows.filter(row => row.selected) ?? [];
  const selectedIds = selected.map(row => row.id);
  const busy = checkMutation.isPending || confirmMutation.isPending;

  async function check() {
    if (!draft || chosen === undefined) return;
    setShowIssues(true);
    if (issues.length) return;
    try {
      setPreview(await checkMutation.mutateAsync(toRequest(draft, chosen, requestId.current)));
    } catch {
      // The error is shown from the mutation state.
    }
  }

  async function confirm() {
    if (!draft || chosen === undefined || !preview?.ok || busy) return;
    try {
      setReceipt(await confirmMutation.mutateAsync(toRequest(draft, chosen, requestId.current)));
    } catch {
      // Same request id on retry: a response lost in transit replays instead of duplicating.
    }
  }

  function reset() {
    setDraft(null);
    setPreview(null);
    setReceipt(null);
    setText("");
    requestId.current = newRequestId();
    confirmMutation.reset();
    checkMutation.reset();
  }

  return (
    <div className={styles.page}>
      <header className={styles.heading}>
        <h1>Bulk import</h1>
        <p>Paste a list, fix what the reader got wrong, then add everyone to an event in one step. Nothing is saved until you confirm.</p>
      </header>
      <QueryState loading={occurrences.isLoading} error={occurrences.error} retry={() => occurrences.refetch()} />
      {occurrences.data && !rows.length && <p className={styles.panel}>No events yet. <Link href="/events">Plan an event</Link> first.</p>}
      {rows.length > 0 && receipt && <Summary receipt={receipt} onAgain={reset} />}
      {rows.length > 0 && !receipt && (
        <>
          <section className={styles.panel} aria-labelledby="import-source">
            <h2 id="import-source">1. Paste your list</h2>
            <div className={styles.controls}>
              <label>
                <span>Event</span>
                <select value={chosen ?? ""} disabled={Boolean(draft)} aria-label="Event to import into"
                  onChange={event => setChosen(Number(event.target.value))}>
                  {rows.map(row => <option key={row.id} value={row.id} disabled={row.closed}>
                    {row.name} · {row.date}{row.closed ? " (closed)" : ""}
                  </option>)}
                </select>
              </label>
              <label>
                <span>Gifts with no marker are</span>
                <select value={plainStatus} disabled={Boolean(draft)} aria-label="Status for gifts with no marker"
                  onChange={event => setPlainStatus(event.target.value as GiftState)}>
                  {giftStatuses.map(status => <option key={status} value={status}>{stateLabel[status]}</option>)}
                </select>
              </label>
            </div>
            <textarea className={styles.paste} rows={9} aria-label="Pasted list" value={text}
              disabled={Boolean(draft)} placeholder={"Nana - candle, glasses holder\nSam and Jordan\nCasey - frother, still need syrups"}
              onChange={event => setText(event.target.value)} />
            {event?.closed && <p role="alert" className={styles.error}>This event is closed. Reopen it to import.</p>}
            {rollCall.error && <p role="alert" className={styles.error}>Could not load the people for this event. Try again.</p>}
            <div className={styles.actions}>
              {!draft
                ? <Button type="button" disabled={!text.trim() || chosen === undefined || Boolean(event?.closed) || rollCall.isLoading} onClick={startReview}>Review the list</Button>
                : <Button type="button" variant="outline" disabled={busy} onClick={reset}>Start over</Button>}
            </div>
          </section>

          {draft && (
            <section className={styles.panel} aria-labelledby="import-review">
              <h2 id="import-review">2. Review and correct</h2>
              <p className={styles.hint}>{draft.rows.length} recipient{draft.rows.length === 1 ? "" : "s"}. Everything below can be edited.</p>
              {draft.title && (
                <p className={styles.notice}>
                  Treated the first line, “{draft.title.text}”, as a title and left it out.{" "}
                  <button type="button" onClick={() => update(titleToRow)}>Use it as a recipient</button>
                </p>
              )}
              <div className={styles.bulk} role="group" aria-label="Actions for several rows">
                <label className={styles.inline}>
                  <input type="checkbox" checked={draft.rows.length > 0 && selected.length === draft.rows.length}
                    onChange={event => update(current => selectAll(current, event.target.checked))} />
                  <span>{selected.length ? `${selected.length} selected` : "Select all"}</span>
                </label>
                <label className={styles.inline}>
                  <span>Group</span>
                  <input list="import-groups" value={bulkGroup} placeholder="Family or group name" aria-label="Group for the selected rows"
                    onChange={event => setBulkGroup(event.target.value)} />
                </label>
                <button type="button" disabled={!selected.length || !bulkGroup.trim()}
                  onClick={() => update(current => setGroup(current, selectedIds, bulkGroup.trim()))}>Put selected in group</button>
                <label className={styles.inline}>
                  <span>Status</span>
                  <select value={bulkStatus} aria-label="Status for gifts" onChange={event => setBulkStatus(event.target.value as GiftState)}>
                    {giftStatuses.map(status => <option key={status} value={status}>{stateLabel[status]}</option>)}
                  </select>
                </label>
                <button type="button" onClick={() => update(current => setStatus(current, bulkStatus, selected.length ? selectedIds : null))}>
                  Set gifts to {stateLabel[bulkStatus]} ({selected.length ? "selected rows" : "all rows"})
                </button>
                <button type="button" disabled={selected.length < 2} onClick={() => update(current => mergeRows(current, selectedIds))}>Merge selected</button>
                <button type="button" disabled={!selected.length} onClick={() => update(current => removeRows(current, selectedIds))}>Remove selected</button>
              </div>
              <ul className={styles.recipients} aria-label="Recipients">
                {draft.rows.map(row => <RecipientRow key={row.id} row={row} people={people} update={update} />)}
              </ul>
              <datalist id="import-groups">{groupNames.map(name => <option key={name} value={name} />)}</datalist>
              <button type="button" className={styles.addRow} onClick={() => update(current => addRow(current))}>Add a recipient</button>

              {(draft.orphans.length > 0 || draft.discarded.length > 0) && (
                <div className={styles.orphans} data-testid="orphans">
                  <h3>Loose lines</h3>
                  <p className={styles.hint}>These had no person. Give each to someone, make it a recipient, or discard it.</p>
                  <ul>
                    {draft.orphans.map(orphan => (
                      <li key={orphan.id}>
                        <span>{orphan.text}</span>
                        <select aria-label={`Give “${orphan.text}” to`} value="" onChange={event => event.target.value && update(current => assignOrphan(current, orphan.id, event.target.value))}>
                          <option value="">Give to…</option>
                          {draft.rows.map(row => <option key={row.id} value={row.id}>{row.name || "New recipient"}</option>)}
                        </select>
                        <button type="button" onClick={() => update(current => orphanToRow(current, orphan.id))}>Make a recipient</button>
                        <button type="button" onClick={() => update(current => discardOrphan(current, orphan.id))}>Discard</button>
                      </li>
                    ))}
                    {draft.discarded.map(orphan => (
                      <li key={orphan.id} data-discarded>
                        <span>Discarded: {orphan.text}</span>
                        <button type="button" onClick={() => update(current => restoreOrphan(current, orphan.id))}>Restore</button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className={styles.confirm}>
                <h2>3. Check and confirm</h2>
                {showIssues && issues.length > 0 && (
                  <div role="alert" className={styles.issues}>
                    <strong>Fix these first</strong>
                    <ul>{issues.map((issue, index) => <li key={index}>{issue.message}</li>)}</ul>
                  </div>
                )}
                {checkMutation.error && <p role="alert" className={styles.error}>{checkMutation.error.message}</p>}
                {preview && !preview.ok && (
                  <div role="alert" className={styles.issues}>
                    <strong>The server found problems</strong>
                    <ul>{preview.problems.map((problem, index) => <li key={index}>{problem.message}</li>)}</ul>
                  </div>
                )}
                {preview?.ok && preview.summary && (
                  <p role="status" className={styles.ready}>
                    Ready: {preview.summary.people_created} new, {preview.summary.people_matched} matched,
                    {" "}{preview.summary.gifts_created} gifts to add{preview.summary.gifts_skipped > 0 && `, ${preview.summary.gifts_skipped} already recorded and skipped`}.
                    {" "}Everything is written together or not at all.
                  </p>
                )}
                {confirmMutation.error && (
                  <p role="alert" className={styles.error}>{confirmMutation.error.message} Nothing was partly saved. You can try again.</p>
                )}
                <div className={styles.actions}>
                  <Button type="button" variant="outline" disabled={busy || draft.rows.length === 0} onClick={check}>
                    {checkMutation.isPending ? "Checking…" : "Check the batch"}
                  </Button>
                  <Button type="button" disabled={busy || !preview?.ok || issues.length > 0} onClick={confirm}>
                    {confirmMutation.isPending ? "Importing…" : "Confirm import"}
                  </Button>
                </div>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
