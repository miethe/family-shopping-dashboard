import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { giftingApi, type RollCallData } from "@/lib/api/gifting";
import { coverage } from "../roll-call";
import { WhoNeedsGifts } from "../WhoNeedsGifts";

vi.mock("@/lib/api/gifting", () => ({
  giftingApi: { rollCall: vi.fn(), match: vi.fn(), planEveryone: vi.fn(), undoMatch: vi.fn() },
}));

const rollCall: RollCallData = {
  name: "Winter gathering",
  date: "2026-12-25",
  closed: false,
  roster: "planned",
  people: [
    { person_id: 3, person_name: "Bluebird", photo_url: null, is_child: true, group: "Kids", target: 4, bought: 1, ideas: 1, remaining: 3 },
    { person_id: 4, person_name: "Finch", photo_url: null, is_child: false, group: "Us", target: 1, bought: 0, ideas: 0, remaining: 1 },
    { person_id: 5, person_name: "Heron", photo_url: null, is_child: false, group: "Extended family", target: 1, bought: 1, ideas: 0, remaining: 0 },
  ],
  ideas: [{ id: 10, name: "Patchwork kit", image_url: null, price: "24" }],
};
const receipt = { placement_id: 123, undo_token: "opaque-receipt" };

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><WhoNeedsGifts id={42} /></QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(giftingApi.rollCall).mockResolvedValue(rollCall);
  vi.mocked(giftingApi.match).mockImplementation(async () => {
    vi.mocked(giftingApi.rollCall).mockResolvedValue({
      ...rollCall, people: [{ ...rollCall.people[0], ideas: 2 }, ...rollCall.people.slice(1)], ideas: [],
    });
    return receipt;
  });
  vi.mocked(giftingApi.undoMatch).mockImplementation(async () => {
    vi.mocked(giftingApi.rollCall).mockResolvedValue(rollCall);
    return { placement_id: receipt.placement_id };
  });
});

describe("Who needs gifts", () => {
  it("shows ordered coverage and matches by tap, with Undo restoring the idea", async () => {
    const user = userEvent.setup();
    mount();
    const list = await screen.findByRole("region", { name: "Who still needs something" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map(row => row.textContent)).toEqual([
      expect.stringContaining("Bluebird"), expect.stringContaining("Finch"), expect.stringContaining("Heron"),
    ]);
    expect(within(rows[0]).getByText("3 to go")).toBeVisible();
    const pips = within(rows[0]).getByRole("img", { name: "1 bought, 1 ideas, target 4" });
    expect(Array.from(pips.querySelectorAll("i")).map(pip => pip.dataset.kind)).toEqual([
      "bought", "idea", "needed", "needed",
    ]);
    expect(within(rows[1]).getByText("Nothing yet")).toBeVisible();
    expect(within(rows[2]).getByText("Done")).toBeVisible();
    expect(within(list).getAllByRole("heading", { level: 3 }).map(heading => heading.textContent))
      .toEqual(["Kids", "Us", "Extended family"]);
    expect(screen.getByText("not counting surprises for you")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Match Patchwork kit" }));
    const matching = screen.getByRole("region", { name: "Who is it for?" });
    expect(within(matching).queryByRole("button", { name: /Heron/ })).toBeNull();
    expect(within(matching).getByRole("button", { name: /Finch/ })).toBeEnabled();
    await user.click(within(matching).getByRole("button", { name: /Bluebird/ }));
    expect(giftingApi.match).toHaveBeenCalledWith(42, 10, 3);
    expect(await screen.findByRole("status")).toHaveTextContent("Patchwork kit matched to Bluebird.");
    expect(screen.getByRole("heading", { name: "0 ideas with no one" })).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(giftingApi.undoMatch).toHaveBeenCalledWith(42, expect.objectContaining(receipt));
    expect(await screen.findByRole("button", { name: "Match Patchwork kit" })).toBeEnabled();
    expect(await screen.findByRole("img", { name: "1 bought, 1 ideas, target 4" })).toBeVisible();
  });

  it("maps target, bought and chosen idea counts to exactly the same remaining label and dots", () => {
    expect(coverage({ target: 3, bought: 0, ideas: 2 })).toEqual({
      dots: ["idea", "idea", "needed"], label: "3 to go", remaining: 3,
    });
    expect(coverage({ target: 2, bought: 1, ideas: 8 })).toEqual({
      dots: ["bought", "idea"], label: "1 to go", remaining: 1,
    });
    expect(coverage({ target: 1, bought: 3, ideas: 2 })).toEqual({
      dots: ["bought"], label: "Done", remaining: 0,
    });
    expect(coverage({ target: 1, bought: 0, ideas: 0 })).toEqual({
      dots: ["needed"], label: "Nothing yet", remaining: 1,
    });
  });

  it("plans a suggested roster in one tap and collapses duplicate ideas", async () => {
    const user = userEvent.setup();
    const ideas = [...rollCall.ideas, { ...rollCall.ideas[0], id: 11 }];
    vi.mocked(giftingApi.rollCall).mockResolvedValue({ ...rollCall, ideas, roster: "suggested" });
    vi.mocked(giftingApi.planEveryone).mockImplementation(async () => {
      vi.mocked(giftingApi.rollCall).mockResolvedValue(rollCall);
      return rollCall;
    });
    mount();
    expect(await screen.findByRole("button", { name: "Match Patchwork kit, 2 copies" })).toBeVisible();
    expect(screen.getByText("×2")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Expand ideas" }));
    expect(screen.getByRole("button", { name: "Collapse ideas" })).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByRole("button", { name: "Plan for everyone" }));
    expect(giftingApi.planEveryone).toHaveBeenCalledWith(42);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Plan for everyone" })).toBeNull());
  });

  it("links an empty household directly to adding a person", async () => {
    vi.mocked(giftingApi.rollCall).mockResolvedValue({ ...rollCall, roster: "suggested", people: [] });
    mount();
    expect(await screen.findByRole("link", { name: "Add people" })).toHaveAttribute("href", "/people/new");
  });

  it("matches a desktop drag onto an eligible row", async () => {
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockReturnValue({ matches: true });
    try {
      mount();
      const source = await screen.findByRole("button", { name: "Match Patchwork kit" });
      const store = new Map<string, string>();
      const dataTransfer = {
        get types() { return [...store.keys()]; },
        setData(type: string, value: string) { store.set(type, value); },
        getData(type: string) { return store.get(type); },
      };
      fireEvent.dragStart(source, { dataTransfer });
      const target = screen.getByText("Finch").closest("li")!;
      fireEvent.dragOver(target, { dataTransfer });
      expect(target).toHaveAttribute("data-over", "true");
      fireEvent.drop(target, { dataTransfer });
      await waitFor(() => expect(giftingApi.match).toHaveBeenCalledWith(42, 10, 4));
    } finally {
      window.matchMedia = original;
    }
  });
});
