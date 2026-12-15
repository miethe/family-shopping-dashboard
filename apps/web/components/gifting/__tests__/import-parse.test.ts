import { describe, expect, it } from "vitest";
import { parseGifts, parseList, splitNames } from "../import-parse";

// Synthetic shape of a household note. No real names.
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

const byName = (text: string, name: string) => parseList(text).rows.find(row => row.name === name)!;

describe("parseList on the synthetic household note", () => {
  const result = parseList(SAMPLE);

  it("takes the title line out of the rows and says so", () => {
    expect(result.title).toEqual({ line: 1, text: "Holiday list" });
    expect(result.rows.map(row => row.name)).not.toContain("Holiday list");
  });

  it("reads one row per recipient, in order", () => {
    expect(result.rows.map(row => row.name)).toEqual([
      "Nana", "Grandpa", "Alex", "Sam and Jordan", "Kid A", "Grandparents/great grands",
      "Casey", "Teachers", "Coaches", "Work secret Santa", "Pat's kids", "Robin", "Drew", "Quinn",
    ]);
  });

  it("splits a/b into two gifts and says it did", () => {
    const nana = byName(SAMPLE, "Nana");
    expect(nana.gifts.map(gift => gift.name)).toEqual(["candle", "puzzle", "glasses holder"]);
    expect(nana.gifts[0].notes).toContain("split-slash");
    expect(nana.gifts[2].notes).toEqual([]);
  });

  it("treats a trailing question mark as an unsure idea", () => {
    const [runner] = byName(SAMPLE, "Grandpa").gifts;
    expect(runner).toMatchObject({ name: "runner", status: "idea" });
    expect(runner.notes).toEqual(["unsure"]);
  });

  it("splits a line on still-need: the rest is in hand, the needed item is to buy", () => {
    const gifts = byName(SAMPLE, "Casey").gifts;
    expect(gifts.map(gift => [gift.name, gift.status])).toEqual([
      ["frother and glass cups", "bought"],
      ["syrups", "to_buy"],
    ]);
  });

  it("pulls a price out of the text", () => {
    const gifts = byName(SAMPLE, "Work secret Santa").gifts;
    expect(gifts.map(gift => [gift.name, gift.price])).toEqual([
      ["gift card", "25"],
      ["book count down", ""],
    ]);
  });

  it("keeps names with no gifts as recipients", () => {
    for (const name of ["Alex", "Teachers", "Coaches", "Grandparents/great grands", "Drew"]) {
      expect(byName(SAMPLE, name).gifts).toEqual([]);
    }
  });

  it("ignores trailing commas and empty dashes", () => {
    expect(byName(SAMPLE, "Quinn").gifts.map(gift => gift.name)).toEqual(["basketball goal"]);
    expect(byName(SAMPLE, "Drew").name).toBe("Drew");
  });

  it("flags A and B for the reviewer instead of choosing", () => {
    expect(byName(SAMPLE, "Sam and Jordan").andParts).toEqual(["Sam", "Jordan"]);
    expect(byName(SAMPLE, "Alex").andParts).toBeNull();
  });

  it("flags a heading candidate with the lines under it, not collective recipients", () => {
    const heading = byName(SAMPLE, "Pat's kids").heading!;
    const lineOf = (name: string) => byName(SAMPLE, name).line;
    expect(heading.followers).toEqual([lineOf("Robin"), lineOf("Drew"), lineOf("Quinn")]);
    expect(byName(SAMPLE, "Teachers").heading).toBeNull();
    expect(byName(SAMPLE, "Drew").heading).toBeNull();
  });

  it("lists an orphan gift line instead of dropping it", () => {
    expect(result.orphans).toEqual([{ line: 17, text: "Loose gift line with no person" }]);
  });

  it("accounts for every non-blank line exactly once", () => {
    const seen = [result.title!.line, ...result.rows.map(row => row.line), ...result.orphans.map(o => o.line)];
    const expected = SAMPLE.split("\n").flatMap((line, index) => (line.trim() ? [index + 1] : []));
    expect([...seen].sort((a, b) => a - b)).toEqual(expected);
  });
});

describe("parseList details", () => {
  it("is deterministic", () => {
    expect(parseList(SAMPLE)).toEqual(parseList(SAMPLE));
  });

  it("uses the chosen default status only for gifts with no marker of their own", () => {
    const rows = parseList("Nana - candle, runner?, still need syrups", { defaultStatus: "bought" }).rows;
    expect(rows[0].gifts.map(gift => [gift.name, gift.status])).toEqual([
      ["candle", "bought"], ["runner", "idea"], ["syrups", "to_buy"],
    ]);
  });

  it("handles windows newlines, bullets and odd spacing", () => {
    const rows = parseList("- Nana -  candle ,  puzzle\r\n* Alex -\r\n1. Sam - mug").rows;
    expect(rows.map(row => [row.name, row.gifts.map(gift => gift.name)])).toEqual([
      ["Nana", ["candle", "puzzle"]], ["Alex", []], ["Sam", ["mug"]],
    ]);
  });

  it("reads dollar prices and quantities", () => {
    const [gift, mug, card] = parseGifts("2x mug $12.50, scarf x3, card $25", 1);
    expect(gift).toMatchObject({ name: "mug", quantity: 2, price: "12.50" });
    expect(mug).toMatchObject({ name: "scarf", quantity: 3, price: "" });
    expect(card).toMatchObject({ name: "card", price: "25" });
  });

  it("keeps hyphenated names whole", () => {
    expect(parseList("Mary-Jo - hat").rows[0]).toMatchObject({ name: "Mary-Jo" });
  });

  it("does not treat a lone title-looking line as a title", () => {
    const result = parseList("Christmas list");
    expect(result.title).toBeNull();
    expect(result.rows).toHaveLength(1);
  });

  it("returns nothing for blank input", () => {
    expect(parseList("  \n\n")).toEqual({ title: null, rows: [], orphans: [] });
  });

  it("notes a comma-only line for checking", () => {
    expect(parseList("Alex, Sam").rows[0].check).toMatch(/commas/);
  });

  it("splits names on and, ampersand and plus", () => {
    expect(splitNames("Sam & Jordan + Pat and Lee")).toEqual(["Sam", "Jordan", "Pat", "Lee"]);
  });
});
