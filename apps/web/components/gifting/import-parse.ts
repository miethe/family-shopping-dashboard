// Deterministic reader for a pasted free-text gift list. No network, no model: the same text
// always gives the same rows. Anything it cannot be sure of is flagged for the reviewer
// instead of guessed, and no line is ever dropped without being listed.

export const giftStatuses = ["idea", "to_buy", "bought", "wrapped", "given"] as const;
export type GiftState = (typeof giftStatuses)[number];

export interface ParsedGift {
  name: string;
  status: GiftState;
  quantity: number;
  /** Plain decimal text, "" when the line gave no price. */
  price: string;
  /** Why the parser chose what it did, shown beside the gift. */
  notes: ("unsure" | "needed" | "split-slash")[];
}

export interface ParsedRow {
  line: number;
  raw: string;
  name: string;
  gifts: ParsedGift[];
  /** "Sam and Jordan": two people or one shared recipient. The reviewer chooses. */
  andParts: string[] | null;
  /** "Pat's kids -": a heading for the lines under it, or a recipient itself. The reviewer chooses. */
  heading: { followers: number[] } | null;
  /** Low-confidence reading the reviewer should look at. */
  check: string | null;
}

export interface ParsedOrphan {
  line: number;
  text: string;
}

export interface ParseResult {
  title: { line: number; text: string } | null;
  rows: ParsedRow[];
  orphans: ParsedOrphan[];
}

export interface ParseOptions {
  /** Status for a gift with no marker of its own. */
  defaultStatus?: GiftState;
}

const SPACE = /[  -​ 　\t]/g;
const BULLET = /^\s*(?:[-*•◦‣]|\d{1,3}[.)])\s+/;
const SEPARATOR = /\s[-–—]\s|\s?[-–—]\s*$|\s?:\s+|\s?:\s*$/;
const NEED = /^(?:still\s+)?(?:need(?:s|ed)?(?:\s+to\s+(?:buy|get))?|to\s+buy|to\s+get)\b[\s:]*/i;
const HEADING_CUE = /'s\b|’s\b|\b(?:kids|children|family|families|cousins|grandkids|crew|team|group)\b/i;
const TITLE_CUE = /\b(?:list|gifts?|ideas|shopping|wish(?:list)?|presents|christmas|xmas|holiday)\b/i;
const PRICE_CARD = /^\$?(\d+(?:\.\d{1,2})?)\s+((?:gift\s*)?card|cash|bucks|dollars?)\b(.*)$/i;
const TRAILING_PRICE = /^(.*\b(?:gift\s*card|card|cash))\s+\$?(\d+(?:\.\d{1,2})?)$/i;

const clean = (text: string) => text.replace(SPACE, " ").replace(/\s+/g, " ").trim();
const trimEnds = (text: string) =>
  clean(text).replace(/^[\s,;.\-–—]+/, "").replace(/[\s,;.\-–—]+$/, "");

function wordCount(text: string) {
  return text.split(/\s+/).filter(Boolean).length;
}

function parseGift(
  piece: string,
  line: number,
  defaultStatus: GiftState,
): ParsedGift | null {
  let text = trimEnds(piece);
  if (!text) return null;
  const notes: ParsedGift["notes"] = [];
  let needed = false;
  const need = NEED.exec(text);
  if (need && text.length > need[0].length) {
    needed = true;
    text = text.slice(need[0].length);
  }
  let unsure = false;
  if (/\?+\s*$/.test(text)) {
    unsure = true;
    text = text.replace(/\s*\?+\s*$/, "");
  }
  let quantity = 1;
  const lead = /^(\d{1,3})\s*x\s+(.+)$/i.exec(text);
  const tail = /^(.+?)\s+x\s*(\d{1,3})$/i.exec(text);
  if (lead) {
    quantity = Number(lead[1]);
    text = lead[2];
  } else if (tail) {
    quantity = Number(tail[2]);
    text = tail[1];
  }
  let price = "";
  const dollar = /\$\s?(\d+(?:\.\d{1,2})?)/.exec(text);
  const card = PRICE_CARD.exec(text);
  const trailing = TRAILING_PRICE.exec(text);
  if (dollar) {
    price = dollar[1];
    text = clean(text.replace(dollar[0], " "));
  } else if (card) {
    price = card[1];
    text = clean(`${card[2]}${card[3]}`);
  } else if (trailing) {
    text = trailing[1];
    price = trailing[2];
  }
  text = trimEnds(text);
  if (!text) return null;
  if (unsure) notes.push("unsure");
  if (needed) notes.push("needed");
  return {
    name: text,
    status: unsure ? "idea" : needed ? "to_buy" : defaultStatus,
    quantity: Math.max(1, quantity),
    price,
    notes,
  };
}

/** "candle/puzzle" may be two gifts or one choice; read it as two and say so. */
function splitSlashes(gift: ParsedGift): ParsedGift[] {
  const parts = gift.name.split(/(?<=[A-Za-z])\s*\/\s*(?=[A-Za-z])/).map(trimEnds).filter(Boolean);
  if (parts.length < 2 || /https?:/i.test(gift.name)) return [gift];
  return parts.map((name, index) => ({
    ...gift,
    name,
    // A price or quantity belongs to the line, not to each half.
    price: index === 0 ? gift.price : "",
    notes: [...gift.notes, "split-slash"],
  }));
}

export function parseGifts(text: string, line = 0, defaultStatus: GiftState = "idea"): ParsedGift[] {
  const gifts = text
    .split(/[,;]/)
    .map(piece => parseGift(piece, line, defaultStatus))
    .filter((gift): gift is ParsedGift => gift !== null)
    .flatMap(splitSlashes);
  // "frother and glass cups, still need syrups": what is listed without a marker is in hand.
  if (gifts.some(gift => gift.notes.includes("needed"))) {
    for (const gift of gifts) {
      if (!gift.notes.includes("needed") && !gift.notes.includes("unsure") && gift.status === defaultStatus) {
        gift.status = "bought";
      }
    }
  }
  return gifts;
}

export function splitNames(name: string): string[] {
  return name
    .split(/\s+(?:and|&|\+)\s+/i)
    .map(trimEnds)
    .filter(Boolean);
}

function readLine(raw: string, number: number, defaultStatus: GiftState) {
  const line = clean(raw.replace(BULLET, ""));
  const separator = SEPARATOR.exec(line);
  let name: string;
  let giftText = "";
  let dangling = false;
  if (separator) {
    name = line.slice(0, separator.index);
    giftText = line.slice(separator.index + separator[0].length);
    dangling = giftText.trim() === "";
  } else {
    const numbered = /^([^\d$]+?)\s+(\$?\d+(?:\.\d{1,2})?\s+\S.*)$/.exec(line);
    if (numbered) {
      name = numbered[1];
      giftText = numbered[2];
    } else {
      name = line;
    }
  }
  name = trimEnds(name).replace(/[\s,;]+$/, "");
  return { name, gifts: parseGifts(giftText, number, defaultStatus), dangling, line };
}

function looksLikeOrphan(line: string, hadSeparator: boolean) {
  if (hadSeparator) return false;
  const words = wordCount(line);
  if (/\b(?:and)\b|&|\/|,|\d/i.test(line)) return false;
  return words >= 4 || (/^[a-z]/.test(line) && words >= 2);
}

export function parseList(input: string, options: ParseOptions = {}): ParseResult {
  const defaultStatus = options.defaultStatus ?? "idea";
  const lines = input.replace(/\r\n?/g, "\n").split("\n");
  const rows: ParsedRow[] = [];
  const orphans: ParsedOrphan[] = [];
  let title: ParseResult["title"] = null;
  const populated = lines.filter(line => clean(line)).length;
  let first = true;

  lines.forEach((raw, index) => {
    const number = index + 1;
    const text = clean(raw);
    if (!text) return;
    const isFirst = first;
    first = false;
    const read = readLine(raw, number, defaultStatus);
    const hadSeparator = SEPARATOR.test(clean(raw.replace(BULLET, "")));
    if (
      isFirst && populated > 1 && !hadSeparator && wordCount(text) <= 4 && TITLE_CUE.test(text)
    ) {
      title = { line: number, text };
      return;
    }
    if (!read.name) {
      // Only a separator and gifts, e.g. "- candle": nobody to give it to.
      orphans.push({ line: number, text: clean(raw) });
      return;
    }
    if (read.gifts.length === 0 && !hadSeparator && looksLikeOrphan(read.line, hadSeparator)) {
      orphans.push({ line: number, text });
      return;
    }
    const names = splitNames(read.name);
    rows.push({
      line: number,
      raw: text,
      name: read.name,
      gifts: read.gifts,
      andParts: names.length > 1 ? names : null,
      heading:
        read.dangling && read.gifts.length === 0 && HEADING_CUE.test(read.name)
          ? { followers: [] }
          : null,
      check:
        read.gifts.length === 0 && /,/.test(read.name)
          ? "This line has commas but no dash. Check whether it is one recipient."
          : null,
    });
  });

  // A heading covers the lines directly under it, up to a blank line or the next heading.
  rows.forEach((row, index) => {
    if (!row.heading) return;
    const followers: number[] = [];
    let expected = row.line + 1;
    for (let next = index + 1; next < rows.length; next += 1) {
      const candidate = rows[next];
      if (candidate.line !== expected || candidate.heading) break;
      followers.push(candidate.line);
      expected += 1;
    }
    row.heading = followers.length ? { followers } : null;
  });
  return { title, rows, orphans };
}
