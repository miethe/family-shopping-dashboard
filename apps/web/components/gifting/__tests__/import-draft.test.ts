import { describe, expect, it } from "vitest";
import {
  addGift, addRow, assignOrphan, buildDraft, choosePerson, discardOrphan, draftFromText, keepAsOne,
  matchPerson, mergeGifts, mergeRows, orphanToRow, removeRows, renameRow, resolveHeading, restoreOrphan,
  selectAll, setGroup, setStatus, splitGift, splitRow, titleToRow, toRequest, validateDraft,
} from "../import-draft";
import type { Draft, PersonOption } from "../import-draft";
import { parseList } from "../import-parse";

const PEOPLE: PersonOption[] = [
  { id: 1, name: "Nana Example" },
  { id: 2, name: "Alexander Example" },
  { id: 3, name: "Sam Sample" },
  { id: 4, name: "Samantha Sample" },
  { id: 5, name: "Robin Example" },
  { id: 6, name: "Casey Example" },
];

const SAMPLE = `Holiday list
Nana - candle/puzzle, glasses holder
Grandpa - runner?
Alex
Sam and Jordan
Kid A - hair brush, outfit
Grandparents/great grands
Casey - frother and glass cups, still need syrups
Teachers
Coaches
Work secret Santa 25 gift card, book count down
Pat's kids -
Robin - toy set
Drew -
Quinn - basketball goal,

Loose gift line with no person`;

const row = (draft: Draft, name: string) => draft.rows.find(item => item.name === name)!;
const fresh = () => draftFromText(SAMPLE, PEOPLE, "idea");

describe("matching names to people", () => {
  it("matches an exact name regardless of case and punctuation", () => {
    expect(matchPerson("  robin   EXAMPLE ", PEOPLE)).toMatchObject({ confidence: "exact" });
    expect(matchPerson("Robin", PEOPLE)).toMatchObject({ confidence: "likely", candidates: [{ id: 5 }] });
  });

  it("matches a nickname to a unique full name", () => {
    expect(matchPerson("Alex", PEOPLE)).toMatchObject({ confidence: "likely", candidates: [{ id: 2 }] });
    expect(matchPerson("Nana", PEOPLE)).toMatchObject({ confidence: "likely", candidates: [{ id: 1 }] });
  });

  it("will not guess between two people who both fit", () => {
    expect(matchPerson("Sam", PEOPLE).confidence).toBe("ambiguous");
    expect(matchPerson("Sam", PEOPLE).candidates.map(person => person.id)).toEqual([3, 4]);
  });

  it("returns none for a stranger, and never matches on a last name alone", () => {
    expect(matchPerson("Quinn", PEOPLE).confidence).toBe("none");
    expect(matchPerson("Example", PEOPLE).confidence).toBe("none");
  });
});

describe("building the draft from the synthetic note", () => {
  const draft = fresh();

  it("defaults a confident match to use-existing and a stranger to create-new", () => {
    expect(row(draft, "Alex").person).toEqual({ kind: "existing", personId: 2 });
    expect(row(draft, "Robin").person).toEqual({ kind: "existing", personId: 5 });
    expect(row(draft, "Casey").person).toEqual({ kind: "existing", personId: 6 });
    expect(row(draft, "Quinn").person).toEqual({ kind: "new", allowDuplicate: false });
  });

  it("leaves an ambiguous match for the reviewer", () => {
    const sam = splitRow(draft, row(draft, "Sam and Jordan").id);
    expect(row(sam, "Sam").person).toEqual({ kind: "unset" });
    expect(validateDraft(sam).some(issue => issue.message.includes("choose an existing person"))).toBe(true);
  });

  it("blocks confirm on every open decision and loose line", () => {
    const messages = validateDraft(draft).map(issue => issue.message);
    expect(messages.some(message => message.includes("shared recipient or two people"))).toBe(true);
    expect(messages.some(message => message.includes("group heading or a recipient"))).toBe(true);
    expect(messages.some(message => message.includes("loose gift line"))).toBe(true);
  });
});

describe("review edits", () => {
  it("splits A and B into two rows; gifts stay with the first", () => {
    let draft = fresh();
    const both = addGift(draft, row(draft, "Sam and Jordan").id, "board game");
    draft = splitRow(both, row(both, "Sam and Jordan").id);
    expect(draft.rows.map(item => item.name)).toContain("Sam");
    expect(draft.rows.map(item => item.name)).toContain("Jordan");
    expect(row(draft, "Sam").gifts.map(gift => gift.name)).toEqual(["board game"]);
    expect(row(draft, "Jordan").gifts).toEqual([]);
  });

  it("keeps A and B as one shared recipient when asked", () => {
    const draft = fresh();
    const kept = keepAsOne(draft, row(draft, "Sam and Jordan").id);
    expect(row(kept, "Sam and Jordan").decision).toBeNull();
  });

  it("turns a heading into a group for the lines directly under it", () => {
    const base = fresh();
    const done = resolveHeading(base, row(base, "Pat's kids").id, true);
    expect(done.rows.map(item => item.name)).not.toContain("Pat's kids");
    for (const name of ["Robin", "Drew", "Quinn"]) expect(row(done, name).group).toBe("Pat's kids");
    expect(row(done, "Teachers").group).toBe("");
    expect(done.rows.length).toBe(base.rows.length - 1);
  });

  it("keeps a heading as a recipient when asked", () => {
    const base = fresh();
    const done = resolveHeading(base, row(base, "Pat's kids").id, false);
    expect(row(done, "Pat's kids").decision).toBeNull();
    expect(row(done, "Robin").group).toBe("");
  });

  it("makes every orphan line be assigned, made a recipient, or discarded", () => {
    let draft = fresh();
    const orphan = draft.orphans[0].id;
    const toNana = assignOrphan(draft, orphan, row(draft, "Nana").id);
    expect(toNana.orphans).toEqual([]);
    expect(row(toNana, "Nana").gifts.map(gift => gift.name)).toContain("Loose gift line with no person");

    const asRow = orphanToRow(draft, orphan);
    expect(asRow.orphans).toEqual([]);
    expect(asRow.rows.map(item => item.name)).toContain("Loose gift line with no person");

    const gone = discardOrphan(draft, orphan);
    expect(gone.orphans).toEqual([]);
    expect(gone.discarded.map(item => item.text)).toEqual(["Loose gift line with no person"]);
    expect(restoreOrphan(gone, orphan).orphans).toHaveLength(1);
    draft = gone;
    expect(validateDraft(draft).some(issue => issue.message.includes("loose gift line"))).toBe(false);
  });

  it("brings the title back as a recipient on request", () => {
    const draft = titleToRow(fresh());
    expect(draft.title).toBeNull();
    expect(draft.rows[0].name).toBe("Holiday list");
  });

  it("merges rows, keeping every gift once and the first name and group", () => {
    let draft = buildDraft(parseList("Alex - mug\nAlexander - mug, scarf"), PEOPLE);
    draft = setGroup(draft, [draft.rows[1].id], "Extended");
    const merged = mergeRows(draft, draft.rows.map(item => item.id));
    expect(merged.rows).toHaveLength(1);
    expect(merged.rows[0].name).toBe("Alex");
    expect(merged.rows[0].gifts.map(gift => gift.name)).toEqual(["mug", "scarf"]);
    expect(merged.rows[0].group).toBe("Extended");
  });

  it("splits and merges gifts", () => {
    let draft = fresh();
    const nana = row(draft, "Nana");
    draft = mergeGifts(draft, nana.id, [nana.gifts[0].id, nana.gifts[1].id]);
    expect(row(draft, "Nana").gifts.map(gift => gift.name)).toEqual(["candle or puzzle", "glasses holder"]);
    draft = splitGift(draft, nana.id, row(draft, "Nana").gifts[0].id);
    // "or" is not a split word: a reviewer who merged by mistake splits on a slash or "and".
    expect(row(draft, "Nana").gifts.map(gift => gift.name)).toEqual(["candle or puzzle", "glasses holder"]);
    draft = splitGift(
      { ...draft, rows: draft.rows.map(item => item.id === nana.id ? { ...item, gifts: [{ ...item.gifts[0], name: "candle / puzzle and lamp" }, item.gifts[1]] } : item) },
      nana.id,
      row(draft, "Nana").gifts[0].id,
    );
    expect(row(draft, "Nana").gifts.map(gift => gift.name)).toEqual(["candle", "puzzle", "lamp", "glasses holder"]);
  });

  it("bulk-assigns a group and bulk-sets status for the selected rows only", () => {
    let draft = fresh();
    const picked = [row(draft, "Nana").id, row(draft, "Grandpa").id];
    draft = setGroup(draft, picked, "Grandparents");
    draft = setStatus(draft, "bought", picked);
    expect(row(draft, "Nana").group).toBe("Grandparents");
    expect(row(draft, "Grandpa").gifts.every(gift => gift.status === "bought")).toBe(true);
    expect(row(draft, "Casey").gifts.map(gift => gift.status)).toEqual(["bought", "to_buy"]);
    expect(row(draft, "Kid A").gifts.every(gift => gift.status === "idea")).toBe(true);
    draft = setStatus(draft, "given", null);
    expect(row(draft, "Kid A").gifts.every(gift => gift.status === "given")).toBe(true);
    expect(selectAll(draft, true).rows.every(item => item.selected)).toBe(true);
  });

  it("renaming re-matches until the reviewer has chosen a person", () => {
    let draft = addRow(fresh(), "Zed");
    const id = draft.rows[draft.rows.length - 1].id;
    expect(draft.rows[draft.rows.length - 1].person.kind).toBe("new");
    draft = renameRow(draft, id, "Casey Example");
    expect(draft.rows.find(item => item.id === id)!.person).toEqual({ kind: "existing", personId: 6 });
    draft = choosePerson(draft, id, { kind: "new", allowDuplicate: true });
    draft = renameRow(draft, id, "Robin");
    expect(draft.rows.find(item => item.id === id)!.person).toEqual({ kind: "new", allowDuplicate: true });
  });
});

describe("validation", () => {
  function resolved() {
    let draft = fresh();
    draft = splitRow(draft, row(draft, "Sam and Jordan").id);
    draft = choosePerson(draft, row(draft, "Sam").id, { kind: "existing", personId: 3 });
    draft = resolveHeading(draft, row(draft, "Pat's kids").id, true);
    draft = discardOrphan(draft, draft.orphans[0].id);
    return draft;
  }

  it("passes once every decision is made", () => {
    expect(validateDraft(resolved())).toEqual([]);
  });

  it("catches the same person in two rows and a silent duplicate name", () => {
    let draft = resolved();
    draft = addRow(draft, "Robin Example");
    draft = choosePerson(draft, draft.rows[draft.rows.length - 1].id, { kind: "new", allowDuplicate: false });
    draft = addRow(draft, "Alex");
    draft = choosePerson(draft, draft.rows[draft.rows.length - 1].id, { kind: "existing", personId: 2 });
    const messages = validateDraft(draft).map(issue => issue.message);
    expect(messages.some(message => message.includes("already exists"))).toBe(true);
    expect(messages.some(message => message.includes("same person"))).toBe(true);
    const allowed = choosePerson(draft, draft.rows[draft.rows.length - 2].id, { kind: "new", allowDuplicate: true });
    expect(validateDraft(allowed).some(issue => issue.message.includes("already exists"))).toBe(false);
  });

  it("catches bad quantities, prices and empty names", () => {
    let draft = resolved();
    const target = row(draft, "Nana");
    draft = { ...draft, rows: draft.rows.map(item => item.id === target.id ? { ...item, gifts: [{ ...item.gifts[0], quantity: "0", price: "abc" }, { ...item.gifts[1], name: " " }] } : item) };
    const messages = validateDraft(draft).map(issue => issue.message).join("\n");
    expect(messages).toMatch(/quantity/);
    expect(messages).toMatch(/price/);
    expect(messages).toMatch(/gift has no name/);
  });

  it("removing rows keeps the rest", () => {
    const draft = resolved();
    expect(removeRows(draft, [row(draft, "Teachers").id]).rows.map(item => item.name)).not.toContain("Teachers");
  });
});

describe("the request", () => {
  it("sends reviewed rows with the existing status vocabulary and decimal prices", () => {
    let draft = fresh();
    draft = splitRow(draft, row(draft, "Sam and Jordan").id);
    draft = choosePerson(draft, row(draft, "Sam").id, { kind: "existing", personId: 3 });
    draft = resolveHeading(draft, row(draft, "Pat's kids").id, true);
    draft = discardOrphan(draft, draft.orphans[0].id);
    const body = toRequest(draft, 7, "00000000-0000-4000-8000-000000000000");
    expect(body.request_id).toBe("00000000-0000-4000-8000-000000000000");
    expect(body.occurrence_id).toBe(7);
    const quinn = body.rows.find(item => item.person.mode === "new" && item.person.name === "Quinn")!;
    expect(quinn.group).toBe("Pat's kids");
    expect(quinn.gifts).toEqual([{ name: "basketball goal", status: "idea", quantity: 1, unit_price: null }]);
    const work = body.rows.find(item => item.person.mode === "new" && item.person.name === "Work secret Santa")!;
    expect(work.gifts[0]).toEqual({ name: "gift card", status: "idea", quantity: 1, unit_price: "25.00" });
    const casey = body.rows.find(item => item.person.mode === "existing" && item.person.person_id === 6)!;
    expect(casey.gifts.map(gift => gift.status)).toEqual(["bought", "to_buy"]);
    const statuses = new Set(body.rows.flatMap(item => item.gifts.map(gift => gift.status)));
    for (const status of statuses) expect(["idea", "to_buy", "bought", "wrapped", "given"]).toContain(status);
    expect(new Set(body.rows.map(item => item.key)).size).toBe(body.rows.length);
  });
});
