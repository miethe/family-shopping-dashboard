import type { GiftingAction, RollCallData } from "@/lib/api/gifting";

const maxInteger = 2_147_483_647;
const controls = /[\p{Cc}\p{Cf}]/u;
const fields = new Set(["type", "recipient", "name", "quantity", "unit_price"]);

export type IntakeDraft = {
  type: GiftingAction["type"];
  name: string;
  recipient: string | number;
  quantity: string;
  unit_price: string;
};

const validInteger = (value: unknown): value is number =>
  typeof value === "number" && Number.isInteger(value) && value > 0 && value <= maxInteger;

const validLabel = (value: unknown): value is string =>
  typeof value === "string" && !controls.test(value) && value.trim().length > 0 &&
  [...value.trim()].length <= 255;

export function validateDetails(draft: IntakeDraft) {
  if (!validLabel(draft.name)) return "Enter a gift name of 1–255 characters without control characters.";
  if (controls.test(draft.quantity) || !/^\d+$/.test(draft.quantity) || !validInteger(Number(draft.quantity))) {
    return "Enter a positive whole quantity.";
  }
  if (draft.unit_price && (controls.test(draft.unit_price) || !/^\d{1,8}(?:\.\d{1,2})?$/.test(draft.unit_price))) {
    return "Enter a USD unit price from 0 to 99999999.99, or leave it blank.";
  }
  return "";
}

function parseProposal(text: string): IntakeDraft {
  const proposal = JSON.parse(text);
  if (!proposal || typeof proposal !== "object" || Array.isArray(proposal)) {
    throw new Error("Paste one JSON proposal object.");
  }
  // A duplicated field would otherwise silently use its last value.
  const keys = [...text.matchAll(/"(?:[^"\\]|\\.)*"(\s*:)?/gs)]
    .filter(token => token[1])
    .map(token => JSON.parse(token[0].slice(0, token[0].lastIndexOf(":"))));
  if (keys.some(key => !fields.has(key)) || new Set(keys).size !== keys.length) {
    throw new Error("Use only type, recipient, name, quantity and unit_price, each at most once.");
  }
  const { type, recipient, name, quantity = 1, unit_price = null } = proposal;
  if (type !== "record_purchase" && type !== "save_idea") {
    throw new Error("Choose record_purchase or save_idea as the proposal type.");
  }
  if (!validLabel(recipient) && !validInteger(recipient)) {
    throw new Error("Use a recipient name or a positive numeric recipient ID.");
  }
  if (!validInteger(quantity)) throw new Error("Quantity must be a positive whole JSON number.");
  if (unit_price !== null && (typeof unit_price !== "string" || !unit_price)) {
    throw new Error("Use a decimal string or null for unit_price.");
  }
  return { type, recipient, name: typeof name === "string" ? name : "", quantity: String(quantity), unit_price: unit_price ?? "" };
}

function parseSentence(text: string): IntakeDraft {
  const value = text.replace(/[.!?]$/, "");
  const guidance = "Enter one simple idea or purchase, such as “I bought a puzzle for Robin for $18” or “A sketchbook might be nice for Robin.”";
  if (/\b(and|or|but|also|plus|either|both|then|another|as well as)\b|[,;&+\r\n]/i.test(value) || controls.test(value)) {
    throw new Error(guidance);
  }
  const bought = value.match(/^i bought (?:(a|an|the) )?(.+?) for (.+?)(?: for \$(\d+(?:\.\d{1,2})?))?$/i);
  const idea = value.match(/^(a|an) (.+?) (?:might be nice|would be nice|could be nice) for (.+)$/i);
  const match = bought ?? idea;
  if (!match || /[.!?$]|\bfor\b/i.test(match[2]) || /[.!?$]|\bfor\b/i.test(match[3]) ||
      !validLabel(match[3])) {
    throw new Error(guidance);
  }

  const name = match[2].trim();
  if (/^(?:\d|some\b|a few\b|a couple\b|several\b|many\b|two\b|three\b|four\b|five\b|six\b|seven\b|eight\b|nine\b|ten\b)/i.test(name)) {
    throw new Error("Enter one gift without a quantity in its name. You can set the quantity during review.");
  }
  return {
    type: bought ? "record_purchase" : "save_idea",
    name,
    recipient: match[3].trim(),
    quantity: /^an?$/i.test(match[1] ?? "") ? "1" : "",
    unit_price: bought?.[4] ?? "",
  };
}

export function parseIntake(raw: string): IntakeDraft {
  const text = raw.trim();
  let draft: IntakeDraft;
  try {
    draft = ["{", "[", '"'].includes(text[0]) ? parseProposal(text) : parseSentence(text);
  } catch (error) {
    if (error instanceof SyntaxError) throw new Error("Paste valid JSON for one proposal.");
    throw error;
  }
  const issue = validateDetails({ ...draft, quantity: draft.quantity || "1" });
  if (issue) throw new Error(issue);
  return draft;
}

const normalizedName = (value: string) => value.trim().toLowerCase();

export function resolveRecipient(data: RollCallData, recipient: IntakeDraft["recipient"]) {
  const people = data.roster === "suggested" ? [] : data.people;
  const suggestions = [...(data.suggested_people ?? []), ...(data.roster === "suggested" ? data.people : [])];
  const matches = [...people, ...suggestions].filter(row => {
    if (typeof recipient === "number") return row.person_id === recipient;
    const name = normalizedName(row.person_name);
    const mention = normalizedName(recipient);
    return name === mention || name.split(/\s+/)[0] === mention;
  });
  if (matches.length > 1) return { personId: "", message: "Several people have that name. Select the intended planned recipient." };
  const found = matches[0];
  if (found && people.includes(found)) return { personId: String(found.person_id), message: "" };
  return {
    personId: "",
    message: found
      ? "This recipient is suggested. Add them to the event plan, then review the proposal again."
      : "This recipient isn’t on the event roster. Choose the intended planned recipient or update the event plan.",
  };
}

export function requestId() {
  if (globalThis.crypto.randomUUID) return globalThis.crypto.randomUUID();
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
