// The reviewable draft behind the bulk import page: matching names to people, the edits a
// reviewer can make, the checks that stop a confirm, and the exact request that confirm sends.
// Pure functions over plain data so every rule is testable without rendering.

import { parseGifts, parseList, splitNames } from "./import-parse";
import type { GiftState, ParsedGift, ParseResult } from "./import-parse";

export interface PersonOption {
  id: number;
  name: string;
}

export type PersonConfidence = "exact" | "likely" | "ambiguous" | "none";
export interface PersonMatch {
  confidence: PersonConfidence;
  candidates: PersonOption[];
}

export type PersonChoice =
  | { kind: "existing"; personId: number }
  | { kind: "new"; allowDuplicate: boolean }
  | { kind: "unset" };

export interface DraftGift {
  id: string;
  name: string;
  status: GiftState;
  quantity: string;
  price: string;
  notes: ParsedGift["notes"];
}

export type Decision =
  | { kind: "and"; parts: string[] }
  | { kind: "heading"; followers: number[] };

export interface DraftRow {
  id: string;
  line: number | null;
  name: string;
  person: PersonChoice;
  /** True once the reviewer picked a person themselves; renaming then leaves it alone. */
  personTouched: boolean;
  match: PersonMatch;
  group: string;
  gifts: DraftGift[];
  decision: Decision | null;
  check: string | null;
  selected: boolean;
}

export interface DraftOrphan {
  id: string;
  line: number;
  text: string;
}

export interface Draft {
  title: { line: number; text: string } | null;
  rows: DraftRow[];
  orphans: DraftOrphan[];
  discarded: DraftOrphan[];
  people: PersonOption[];
  defaultStatus: GiftState;
  seq: number;
}

export interface Issue {
  rowId: string | null;
  message: string;
}

// ---------------------------------------------------------------- matching people

const NICKNAMES = [
  ["alex", "alexander", "alexandra", "alexis", "lex"],
  ["sam", "samuel", "samantha"],
  ["ben", "benjamin", "benny"],
  ["will", "william", "bill", "billy", "willy"],
  ["bob", "robert", "rob", "bobby", "robbie"],
  ["jim", "james", "jimmy", "jamie"],
  ["mike", "michael", "mikey"],
  ["dave", "david"],
  ["dan", "daniel", "danny"],
  ["tom", "thomas", "tommy"],
  ["joe", "joseph", "joey"],
  ["matt", "matthew"],
  ["nick", "nicholas", "nicky"],
  ["chris", "christopher", "christine", "christina", "tina"],
  ["kate", "katherine", "katie", "kathy", "kat", "catherine"],
  ["liz", "elizabeth", "beth", "lizzie", "betsy", "eliza"],
  ["jen", "jennifer", "jenny"],
  ["jess", "jessica", "jessie"],
  ["becky", "rebecca", "becca"],
  ["meg", "megan", "margaret", "maggie", "peggy"],
  ["pat", "patrick", "patricia", "patty", "trish"],
  ["ted", "theodore", "teddy", "edward", "ed", "eddie"],
  ["tim", "timothy"],
  ["steve", "steven", "stephen"],
  ["andy", "andrew", "drew"],
  ["tony", "anthony"],
  ["abby", "abigail"],
  ["sue", "susan", "susie", "suzanne"],
  ["nate", "nathan", "nathaniel"],
  ["zach", "zachary", "zack"],
  ["josh", "joshua"],
  ["rick", "richard", "ricky", "dick"],
  ["greg", "gregory"],
  ["jake", "jacob"],
  ["hank", "henry", "harry"],
  ["jack", "john", "johnny"],
  ["sandy", "sandra"],
  ["debbie", "deborah", "deb"],
  ["gram", "grandma", "grammy", "nana", "gran"],
  ["gramps", "grandpa", "grandad", "granddad", "pop", "papa"],
];
const nickGroup = new Map<string, number>();
NICKNAMES.forEach((group, index) => group.forEach(name => nickGroup.set(name, index)));

export function nameTokens(name: string): string[] {
  return name
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/['’]s\b/g, "")
    .replace(/[^a-z0-9\s]/g, " ")
    .split(/\s+/)
    .filter(Boolean);
}

const sameToken = (a: string, b: string) =>
  a === b || (nickGroup.has(a) && nickGroup.get(a) === nickGroup.get(b));

function tokensMatch(input: string[], person: string[]): boolean {
  if (input.length === 1) return person.length > 0 && sameToken(input[0], person[0]);
  if (input.length > person.length) return false;
  const free = [...person];
  return input.every(token => {
    const at = free.findIndex(candidate => sameToken(token, candidate));
    if (at === -1) return false;
    free.splice(at, 1);
    return true;
  });
}

export function matchPerson(name: string, people: PersonOption[]): PersonMatch {
  const input = nameTokens(name);
  if (!input.length) return { confidence: "none", candidates: [] };
  const key = input.join(" ");
  const exact = people.filter(person => nameTokens(person.name).join(" ") === key);
  if (exact.length === 1) return { confidence: "exact", candidates: exact };
  if (exact.length > 1) return { confidence: "ambiguous", candidates: exact };
  const near = people.filter(person => tokensMatch(input, nameTokens(person.name)));
  if (near.length === 1) return { confidence: "likely", candidates: near };
  if (near.length > 1) return { confidence: "ambiguous", candidates: near };
  return { confidence: "none", candidates: [] };
}

function choiceFor(match: PersonMatch): PersonChoice {
  if (match.confidence === "exact" || match.confidence === "likely") {
    return { kind: "existing", personId: match.candidates[0].id };
  }
  if (match.confidence === "ambiguous") return { kind: "unset" };
  return { kind: "new", allowDuplicate: false };
}

// ---------------------------------------------------------------- building a draft

function nextId(draft: Draft, prefix: string): [Draft, string] {
  const seq = draft.seq + 1;
  return [{ ...draft, seq }, `${prefix}${seq}`];
}

function toGift(gift: ParsedGift, id: string): DraftGift {
  return {
    id,
    name: gift.name,
    status: gift.status,
    quantity: String(gift.quantity),
    price: gift.price,
    notes: gift.notes,
  };
}

function makeRow(
  draft: Draft,
  fields: Partial<Omit<DraftRow, "gifts">> & { name: string; gifts?: (ParsedGift | DraftGift)[] },
): [Draft, DraftRow] {
  let next = draft;
  let id: string;
  [next, id] = nextId(next, "row");
  const gifts = (fields.gifts ?? []).map(gift => {
    if ("id" in gift) return gift;
    let giftId: string;
    [next, giftId] = nextId(next, "gift");
    return toGift(gift, giftId);
  });
  const match = matchPerson(fields.name, next.people);
  return [
    next,
    {
      id,
      line: null,
      person: choiceFor(match),
      personTouched: false,
      match,
      group: "",
      decision: null,
      check: null,
      selected: false,
      ...fields,
      gifts,
    },
  ];
}

export function buildDraft(
  parsed: ParseResult,
  people: PersonOption[],
  defaultStatus: GiftState = "idea",
): Draft {
  let draft: Draft = {
    title: parsed.title,
    rows: [],
    orphans: [],
    discarded: [],
    people,
    defaultStatus,
    seq: 0,
  };
  for (const parsedRow of parsed.rows) {
    let row: DraftRow;
    [draft, row] = makeRow(draft, {
      name: parsedRow.name,
      line: parsedRow.line,
      gifts: parsedRow.gifts,
      check: parsedRow.check,
      decision: parsedRow.heading
        ? { kind: "heading", followers: parsedRow.heading.followers }
        : parsedRow.andParts
          ? { kind: "and", parts: parsedRow.andParts }
          : null,
    });
    draft = { ...draft, rows: [...draft.rows, row] };
  }
  for (const orphan of parsed.orphans) {
    let id: string;
    [draft, id] = nextId(draft, "orphan");
    draft = { ...draft, orphans: [...draft.orphans, { id, ...orphan }] };
  }
  return draft;
}

export function draftFromText(text: string, people: PersonOption[], defaultStatus: GiftState): Draft {
  return buildDraft(parseList(text, { defaultStatus }), people, defaultStatus);
}

// ---------------------------------------------------------------- edits

const mapRow = (draft: Draft, id: string, change: (row: DraftRow) => DraftRow): Draft => ({
  ...draft,
  rows: draft.rows.map(row => (row.id === id ? change(row) : row)),
});

export function renameRow(draft: Draft, id: string, name: string): Draft {
  return mapRow(draft, id, row => {
    if (row.personTouched) return { ...row, name };
    const match = matchPerson(name, draft.people);
    return { ...row, name, match, person: choiceFor(match) };
  });
}

export function choosePerson(draft: Draft, id: string, person: PersonChoice): Draft {
  return mapRow(draft, id, row => ({ ...row, person, personTouched: true }));
}

export function setGroup(draft: Draft, ids: string[], group: string): Draft {
  return { ...draft, rows: draft.rows.map(row => (ids.includes(row.id) ? { ...row, group } : row)) };
}

export function setStatus(draft: Draft, status: GiftState, ids: string[] | null): Draft {
  return {
    ...draft,
    rows: draft.rows.map(row =>
      ids === null || ids.includes(row.id)
        ? { ...row, gifts: row.gifts.map(gift => ({ ...gift, status })) }
        : row,
    ),
  };
}

export function toggleSelected(draft: Draft, id: string, selected: boolean): Draft {
  return mapRow(draft, id, row => ({ ...row, selected }));
}

export function selectAll(draft: Draft, selected: boolean): Draft {
  return { ...draft, rows: draft.rows.map(row => ({ ...row, selected })) };
}

export function removeRows(draft: Draft, ids: string[]): Draft {
  return { ...draft, rows: draft.rows.filter(row => !ids.includes(row.id)) };
}

export function addRow(draft: Draft, name = ""): Draft {
  const [next, row] = makeRow(draft, { name });
  return { ...next, rows: [...next.rows, row] };
}

export function addGift(draft: Draft, rowId: string, name = ""): Draft {
  const seq = draft.seq + 1;
  const gift: DraftGift = {
    id: `gift${seq}`,
    name,
    status: draft.defaultStatus,
    quantity: "1",
    price: "",
    notes: [],
  };
  return mapRow({ ...draft, seq }, rowId, row => ({ ...row, gifts: [...row.gifts, gift] }));
}

export function updateGift(
  draft: Draft,
  rowId: string,
  giftId: string,
  change: Partial<Omit<DraftGift, "id">>,
): Draft {
  return mapRow(draft, rowId, row => ({
    ...row,
    gifts: row.gifts.map(gift => (gift.id === giftId ? { ...gift, ...change } : gift)),
  }));
}

export function removeGift(draft: Draft, rowId: string, giftId: string): Draft {
  return mapRow(draft, rowId, row => ({ ...row, gifts: row.gifts.filter(gift => gift.id !== giftId) }));
}

/** Join "candle" and "puzzle" back into one gift when they were alternatives. */
export function mergeGifts(draft: Draft, rowId: string, giftIds: string[]): Draft {
  return mapRow(draft, rowId, row => {
    const picked = row.gifts.filter(gift => giftIds.includes(gift.id));
    if (picked.length < 2) return row;
    const [first, ...rest] = picked;
    const merged: DraftGift = {
      ...first,
      name: picked.map(gift => gift.name).join(" or "),
      price: first.price || rest.find(gift => gift.price)?.price || "",
      notes: [],
    };
    return {
      ...row,
      gifts: row.gifts.flatMap(gift =>
        gift.id === first.id ? [merged] : giftIds.includes(gift.id) ? [] : [gift],
      ),
    };
  });
}

/** Split one gift on a slash or "and" the reviewer decides was two things. */
export function splitGift(draft: Draft, rowId: string, giftId: string): Draft {
  const gift = draft.rows.find(row => row.id === rowId)?.gifts.find(item => item.id === giftId);
  if (!gift) return draft;
  const parts = gift.name.split(/\s*(?:\/|\band\b|&)\s*/i).map(part => part.trim()).filter(Boolean);
  if (parts.length < 2) return draft;
  let seq = draft.seq;
  const made = parts.map((name, index) => ({
    ...gift,
    id: `gift${++seq}`,
    name,
    price: index === 0 ? gift.price : "",
    notes: [],
  }));
  return mapRow({ ...draft, seq }, rowId, row => ({
    ...row,
    gifts: row.gifts.flatMap(item => (item.id === giftId ? made : [item])),
  }));
}

/** Split "A and B" into two people. Gifts stay with the first. */
export function splitRow(draft: Draft, rowId: string, parts?: string[]): Draft {
  const row = draft.rows.find(item => item.id === rowId);
  if (!row) return draft;
  const names = parts ?? (row.decision?.kind === "and" ? row.decision.parts : splitNames(row.name));
  if (names.length < 2) return draft;
  let next = draft;
  const made: DraftRow[] = names.map((name, index) => {
    let created: DraftRow;
    [next, created] = makeRow(next, {
      name,
      group: row.group,
      line: row.line,
      gifts: index === 0 ? row.gifts : [],
      selected: row.selected,
    });
    return created;
  });
  return { ...next, rows: next.rows.flatMap(item => (item.id === rowId ? made : [item])) };
}

/** "Sam and Jordan" stays as one shared recipient. */
export function keepAsOne(draft: Draft, rowId: string): Draft {
  return mapRow(draft, rowId, row => ({ ...row, decision: null }));
}

export function resolveHeading(draft: Draft, rowId: string, asHeading: boolean): Draft {
  const row = draft.rows.find(item => item.id === rowId);
  if (!row || row.decision?.kind !== "heading") return draft;
  if (!asHeading) return mapRow(draft, rowId, item => ({ ...item, decision: null }));
  const followers = row.decision.followers;
  const label = row.name.trim();
  return {
    ...draft,
    rows: draft.rows
      .filter(item => item.id !== rowId)
      .map(item =>
        item.line !== null && followers.includes(item.line) && !item.group
          ? { ...item, group: label }
          : item,
      ),
  };
}

/** Merge several rows into the first one: all gifts kept, the first name and group win. */
export function mergeRows(draft: Draft, ids: string[]): Draft {
  const picked = draft.rows.filter(row => ids.includes(row.id));
  if (picked.length < 2) return draft;
  const [first, ...rest] = picked;
  const seen = new Set(first.gifts.map(gift => gift.name.trim().toLowerCase()));
  const extra = rest.flatMap(row => row.gifts).filter(gift => {
    const key = gift.name.trim().toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  const merged: DraftRow = {
    ...first,
    group: first.group || rest.find(row => row.group)?.group || "",
    gifts: [...first.gifts, ...extra],
    decision: null,
    selected: false,
  };
  return {
    ...draft,
    rows: draft.rows.flatMap(row =>
      row.id === first.id ? [merged] : ids.includes(row.id) ? [] : [row],
    ),
  };
}

export function assignOrphan(draft: Draft, orphanId: string, rowId: string): Draft {
  const orphan = draft.orphans.find(item => item.id === orphanId);
  const row = draft.rows.find(item => item.id === rowId);
  if (!orphan || !row) return draft;
  let next: Draft = { ...draft, orphans: draft.orphans.filter(item => item.id !== orphanId) };
  const parsed = parseGifts(orphan.text, orphan.line, draft.defaultStatus);
  const gifts = (parsed.length ? parsed : [{ name: orphan.text, status: draft.defaultStatus, quantity: 1, price: "", notes: [] }])
    .map(gift => {
      next = { ...next, seq: next.seq + 1 };
      return toGift(gift as ParsedGift, `gift${next.seq}`);
    });
  return mapRow(next, rowId, item => ({ ...item, gifts: [...item.gifts, ...gifts] }));
}

export function orphanToRow(draft: Draft, orphanId: string): Draft {
  const orphan = draft.orphans.find(item => item.id === orphanId);
  if (!orphan) return draft;
  const [next, row] = makeRow(
    { ...draft, orphans: draft.orphans.filter(item => item.id !== orphanId) },
    { name: orphan.text, line: orphan.line },
  );
  return { ...next, rows: [...next.rows, row] };
}

export function discardOrphan(draft: Draft, orphanId: string): Draft {
  const orphan = draft.orphans.find(item => item.id === orphanId);
  if (!orphan) return draft;
  return {
    ...draft,
    orphans: draft.orphans.filter(item => item.id !== orphanId),
    discarded: [...draft.discarded, orphan],
  };
}

export function restoreOrphan(draft: Draft, orphanId: string): Draft {
  const orphan = draft.discarded.find(item => item.id === orphanId);
  if (!orphan) return draft;
  return {
    ...draft,
    discarded: draft.discarded.filter(item => item.id !== orphanId),
    orphans: [...draft.orphans, orphan],
  };
}

/** The title line was really a recipient. */
export function titleToRow(draft: Draft): Draft {
  if (!draft.title) return draft;
  const [next, row] = makeRow({ ...draft, title: null }, { name: draft.title.text, line: draft.title.line });
  return { ...next, rows: [row, ...next.rows] };
}

// ---------------------------------------------------------------- checks

const PRICE = /^\d{1,8}(?:\.\d{1,2})?$/;

export function validateDraft(draft: Draft): Issue[] {
  const issues: Issue[] = [];
  const add = (rowId: string | null, message: string) => issues.push({ rowId, message });
  if (draft.rows.length === 0) add(null, "Add at least one recipient.");
  if (draft.orphans.length) {
    add(null, `${draft.orphans.length} loose gift line${draft.orphans.length === 1 ? "" : "s"} still need a person or to be discarded.`);
  }
  const used = new Map<number, DraftRow>();
  const names = new Map<string, DraftRow[]>();
  const taken = new Set(draft.people.map(person => nameTokens(person.name).join(" ")));
  for (const row of draft.rows) {
    const label = row.name.trim() || "A new row";
    if (row.decision?.kind === "and") add(row.id, `${label}: choose one shared recipient or two people.`);
    if (row.decision?.kind === "heading") add(row.id, `${label}: choose a group heading or a recipient.`);
    if (!row.name.trim()) add(row.id, "Give this recipient a name.");
    if (row.name.trim().length > 100) add(row.id, `${label}: name is too long.`);
    if (row.person.kind === "unset") add(row.id, `${label}: choose an existing person or create a new one.`);
    if (row.person.kind === "existing") {
      const other = used.get(row.person.personId);
      if (other) add(row.id, `${label} and ${other.name.trim() || "another row"} are the same person. Merge the rows.`);
      else used.set(row.person.personId, row);
    }
    if (row.person.kind === "new") {
      const key = nameTokens(row.name).join(" ");
      names.set(key, [...(names.get(key) ?? []), row]);
      if (key && taken.has(key) && !row.person.allowDuplicate) {
        add(row.id, `${label}: a person with this name already exists. Use them, or choose to create a second one.`);
      }
    }
    if (row.group.trim().length > 100) add(row.id, `${label}: group name is too long.`);
    for (const gift of row.gifts) {
      if (!gift.name.trim()) add(row.id, `${label}: a gift has no name.`);
      if (gift.name.trim().length > 255) add(row.id, `${label}: a gift name is too long.`);
      if (!/^\d{1,3}$/.test(gift.quantity.trim()) || Number(gift.quantity) < 1) {
        add(row.id, `${label}: quantity for ${gift.name.trim() || "a gift"} must be a whole number from 1 to 999.`);
      }
      if (gift.price.trim() && !PRICE.test(gift.price.trim())) {
        add(row.id, `${label}: price for ${gift.name.trim() || "a gift"} must be a number such as 12.50.`);
      }
    }
  }
  for (const rows of names.values()) {
    if (rows.length > 1 && !rows.every(row => row.person.kind === "new" && row.person.allowDuplicate)) {
      for (const row of rows) add(row.id, `${row.name.trim()} appears more than once as a new person. Merge the rows.`);
    }
  }
  return issues;
}

// ---------------------------------------------------------------- the request

export interface ImportRequestBody {
  request_id: string;
  occurrence_id: number;
  rows: {
    key: string;
    person:
      | { mode: "existing"; person_id: number }
      | { mode: "new"; name: string; allow_duplicate: boolean };
    group: string | null;
    gifts: { name: string; status: GiftState; quantity: number; unit_price: string | null }[];
  }[];
}

export function toRequest(draft: Draft, occurrenceId: number, requestId: string): ImportRequestBody {
  return {
    request_id: requestId,
    occurrence_id: occurrenceId,
    rows: draft.rows.map(row => ({
      key: row.id,
      person:
        row.person.kind === "existing"
          ? { mode: "existing", person_id: row.person.personId }
          : { mode: "new", name: row.name.trim(), allow_duplicate: row.person.kind === "new" && row.person.allowDuplicate },
      group: row.group.trim() || null,
      gifts: row.gifts.map(gift => ({
        name: gift.name.trim(),
        status: gift.status,
        quantity: Number(gift.quantity),
        unit_price: gift.price.trim() ? Number(gift.price).toFixed(2) : null,
      })),
    })),
  };
}
