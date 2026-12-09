import { readFileSync } from "node:fs";
import path from "node:path";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { giftingApi, type RollCallData } from "@/lib/api/gifting";
import styles from "../roll-call.module.css";
import { WhoNeedsGifts } from "../WhoNeedsGifts";

vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: null, token: null, loading: false }) }));

vi.mock("@/lib/api/gifting", () => ({
  giftingApi: { rollCall: vi.fn(), match: vi.fn(), planEveryone: vi.fn(), allowance: vi.fn(), undoMatch: vi.fn() },
}));

// jsdom applies no media queries, so this test evaluates the stylesheet's own display rules
// against the rendered pips: the real selectors, matched by the DOM, in source order.
const COMPACT = "(max-width: 399px)";
type Rule = { selector: string; display: string; media: string | null };

function displayRules(css: string): Rule[] {
  const rules: Rule[] = [];
  const source = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const walk = (text: string, media: string | null) => {
    let index = 0;
    while (index < text.length) {
      const open = text.indexOf("{", index);
      if (open < 0) break;
      const prelude = text.slice(index, open).trim();
      let depth = 1;
      let close = open + 1;
      while (depth > 0 && close < text.length) {
        if (text[close] === "{") depth += 1;
        if (text[close] === "}") depth -= 1;
        close += 1;
      }
      const body = text.slice(open + 1, close - 1);
      if (prelude.startsWith("@media")) walk(body, prelude.slice("@media".length).trim());
      else {
        const display = /(?:^|;)\s*display\s*:\s*([^;]+)/.exec(body)?.[1].trim();
        if (display) {
          for (const selector of prelude.split(",")) rules.push({ selector: selector.trim(), display, media });
        }
      }
      index = close;
    }
  };
  walk(source, null);
  return rules;
}

const css = readFileSync(path.resolve(__dirname, "../roll-call.module.css"), "utf8");
const rules = displayRules(css);
const scoped = (selector: string) =>
  selector.replace(/\.([A-Za-z][\w-]*)/g, (_, name: string) => `.${(styles as Record<string, string>)[name] ?? name}`);

function shown(pips: Element, compact: boolean) {
  return [...pips.children].filter((element) => {
    let display = "inline";
    for (const rule of rules) {
      if (rule.media !== null && !(compact && rule.media === COMPACT)) continue;
      if (element.matches(scoped(rule.selector))) display = rule.display;
    }
    return display !== "none";
  });
}

function view(pips: Element, compact: boolean) {
  const visible = shown(pips, compact);
  return {
    dots: visible.filter((element) => element.tagName === "I").length,
    overflow: visible.filter((element) => element.tagName === "SMALL").map((element) => element.textContent),
  };
}

async function pipsFor(target: number) {
  const person = {
    person_id: 3, person_name: "Bluebird", photo_url: null, is_child: true, group: "Kids",
    target, bought: 0, ideas: 0, remaining: target,
  };
  const data: RollCallData = {
    name: "Winter gathering", date: "2026-12-25", closed: false, roster: "planned",
    people: [person], suggested_people: [], ideas: [],
  };
  vi.mocked(giftingApi.rollCall).mockResolvedValue(data);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><WhoNeedsGifts id={42} /></QueryClientProvider>);
  return screen.findByRole("img", { name: `0 bought, 0 ideas, target ${target}` });
}

describe("roll-call dot cap", () => {
  it("switches between the compact and wide caps at 400px", () => {
    const media = new Set(rules.map((rule) => rule.media).filter(Boolean));
    expect(media.has(COMPACT)).toBe(true);
  });

  it.each([
    // target, below 400px, from 400px
    [3, { dots: 3, overflow: [] }, { dots: 3, overflow: [] }],
    [5, { dots: 5, overflow: [] }, { dots: 5, overflow: [] }],
    [6, { dots: 5, overflow: ["+1"] }, { dots: 6, overflow: [] }],
    [8, { dots: 5, overflow: ["+3"] }, { dots: 8, overflow: [] }],
    [12, { dots: 5, overflow: ["+7"] }, { dots: 8, overflow: ["+4"] }],
  ])("target %i shows 5 dots below 400px and 8 from 400px, +N for the rest", async (target, compact, wide) => {
    const pips = await pipsFor(target);
    expect(view(pips, true)).toEqual(compact);
    expect(view(pips, false)).toEqual(wide);
  });
});
