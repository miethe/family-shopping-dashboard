import { describe, expect, it } from "vitest";
import { parseIntake, resolveRecipient, validateDetails } from "../agent-intake";
import type { RollCallData } from "@/lib/api/gifting";

describe("intake validation", () => {
  it("stages the same action shape from a sentence and a proposal", () => {
    expect(parseIntake("I bought a rain gauge for Robin for $18.00")).toEqual(
      parseIntake('{"type":"record_purchase","recipient":"Robin","name":"rain gauge","unit_price":"18.00"}'),
    );
    expect(parseIntake("A sketchbook might be nice for Robin.")).toEqual({
      type: "save_idea", recipient: "Robin", name: "sketchbook", quantity: "1", unit_price: "",
    });
    expect(parseIntake('{"type":"save_idea","recipient":14,"name":"kite","quantity":2}')).toMatchObject({
      type: "save_idea", recipient: 14, quantity: "2", unit_price: "",
    });
  });

  it.each([
    "We need teacher gifts",
    "I bought a puzzle for Robin and a book for Sam",
    "I bought a puzzle for Robin; wrapped a kite",
    "I bought a puzzle for Robin. I bought shoes for Sam.",
    "I bought a puzzle for Robin for $-18",
    "I bought two puzzles for Robin",
    "I bought a puzzle for Robin for $3.125",
    "I bought a puzzle for Robin for $999999999",
    "A sketchbook might be nice for Robin or Sam. Can you order it?",
  ])("requires clarification for %s", text => expect(() => parseIntake(text)).toThrow());

  const proposal = { type: "record_purchase", recipient: "Robin", name: "rain gauge" };
  it.each([
    { type: "order_gift" }, { recipient: "Robin", recipient_id: 4 }, { occurrence_id: 1 },
    { quantity: "2" }, { quantity: 0 }, { quantity: 1.5 }, { quantity: -1 }, { quantity: null },
    { quantity: 2147483648 }, { name: "bad\u0000gift" }, { recipient: "bad\nname" },
    { unit_price: -1 }, { unit_price: "-1" }, { unit_price: "1e2" }, { unit_price: "1\t" }, { unit_price: "1\n" },
  ])("rejects invalid proposal fields %j", patch => {
    expect(() => parseIntake(JSON.stringify({ ...proposal, ...patch }))).toThrow();
  });

  it("rejects conflicting JSON keys", () => {
    expect(() => parseIntake('{"type":"save_idea","recipient":"Robin","name":"kite","recipient":14}')).toThrow(/at most once/);
  });

  it("requires a quantity for text that leaves it unspecified", () => {
    expect(validateDetails(parseIntake("I bought rain gauge for Robin"))).toMatch(/quantity/);
  });

  it("treats planned and suggested name conflicts as ambiguous and resolves explicit IDs", () => {
    const robin = { person_id: 9, person_name: "Robin", photo_url: null, is_child: false,
      group: null, bought: 0, ideas: 0, remaining: 1, target: 1 };
    const data: RollCallData = {
      name: "Winter gathering", date: "2026-12-25", closed: false, roster: "planned", ideas: [],
      people: [robin], suggested_people: [{ ...robin, person_id: 10, person_name: "Robin Snow" }],
    };
    expect(resolveRecipient(data, "Robin")).toMatchObject({ personId: "", message: expect.stringContaining("Several") });
    expect(resolveRecipient(data, "Robin Snow")).toMatchObject({ personId: "", message: expect.stringContaining("suggested") });
    expect(resolveRecipient(data, "Unknown")).toMatchObject({ personId: "", message: expect.stringContaining("roster") });
    expect(resolveRecipient(data, 9)).toMatchObject({ personId: "9" });
  });
});
