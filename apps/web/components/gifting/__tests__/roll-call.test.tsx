import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { giftingApi, type RollCallData } from "@/lib/api/gifting";
import { coverage } from "../roll-call";
import { WhoNeedsGifts } from "../WhoNeedsGifts";

vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: null, token: null, loading: false }) }));

vi.mock("@/lib/api/gifting", () => ({
  giftingApi: { rollCall: vi.fn(), match: vi.fn(), planEveryone: vi.fn(), allowance: vi.fn(), undoMatch: vi.fn() },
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
  suggested_people: [],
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
    expect(screen.getByRole("link", { name: "Chat with Confetti" })).toHaveAttribute("href", "/chat?event=42");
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
    expect(screen.getByText("0 ideas with no one")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(giftingApi.undoMatch).toHaveBeenCalledWith(42, expect.objectContaining(receipt));
    expect(await screen.findByRole("button", { name: "Match Patchwork kit" })).toBeEnabled();
    expect(await screen.findByRole("img", { name: "1 bought, 1 ideas, target 4" })).toBeVisible();
  });

  it("maps target, bought and chosen idea counts to exactly the same remaining label and dots", () => {
    expect(coverage({ target: 3, bought: 0, ideas: 2 })).toEqual({
      dots: ["idea", "idea", "needed"], overflow: 0, label: "3 to go", remaining: 3,
    });
    expect(coverage({ target: 2, bought: 1, ideas: 8 })).toEqual({
      dots: ["bought", "idea"], overflow: 0, label: "1 to go", remaining: 1,
    });
    expect(coverage({ target: 1, bought: 3, ideas: 2 })).toEqual({
      dots: ["bought"], overflow: 0, label: "Done", remaining: 0,
    });
    expect(coverage({ target: 1, bought: 0, ideas: 0 })).toEqual({
      dots: ["needed"], overflow: 0, label: "Nothing yet", remaining: 1,
    });
  });

  it("caps coverage at eight dots and prints the overflow", async () => {
    const largeTarget = { ...rollCall.people[0], target: 11, remaining: 10 };
    vi.mocked(giftingApi.rollCall).mockResolvedValue({ ...rollCall, people: [largeTarget] });
    mount();
    const pips = await screen.findByRole("img", { name: "1 bought, 1 ideas, target 11" });
    expect(pips.querySelectorAll("i")).toHaveLength(8);
    expect(pips.lastElementChild).toHaveTextContent("+3");
    expect(screen.getByText("10 to go")).toBeVisible();
  });

  it("renders planned rows and allows matching with an older API payload", async () => {
    const { name, date, closed, people, ideas } = rollCall;
    vi.mocked(giftingApi.rollCall).mockResolvedValue({ name, date, closed, people, ideas });
    mount();
    expect(await screen.findByRole("region", { name: "Who still needs something" })).toBeVisible();
    expect(screen.getByText("Bluebird")).toBeVisible();
    expect(screen.getByRole("button", { name: "Match Patchwork kit" })).toBeEnabled();
    expect(screen.queryByRole("list", { name: "Not planned yet" })).toBeNull();
  });

  it("keeps unplanned rows assignable after the planned groups", async () => {
    const user = userEvent.setup();
    const finch = rollCall.people[1];
    vi.mocked(giftingApi.rollCall).mockResolvedValue({
      ...rollCall, people: [rollCall.people[0]], suggested_people: [finch],
    });
    mount();
    const section = await screen.findByRole("list", { name: "Not planned yet" });
    expect(screen.getAllByRole("heading", { level: 3 }).map(heading => heading.textContent))
      .toEqual(["Kids", "Not planned yet"]);
    expect(screen.getByRole("button", { name: "Add the rest" })).toBeEnabled();
    expect(within(section).getByRole("button", { name: /Finch.*Add/ })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Match Patchwork kit" }));
    await user.click(within(section).getByRole("button", { name: /Finch.*Add/ }));
    expect(giftingApi.match).toHaveBeenCalledWith(42, 10, finch.person_id);
  });

  it("starts planning for one suggestion without selecting an idea", async () => {
    const user = userEvent.setup();
    const finch = rollCall.people[1];
    vi.mocked(giftingApi.rollCall).mockResolvedValue({
      ...rollCall, people: [], roster: "suggested", suggested_people: [finch],
    });
    mount();
    await user.click(await screen.findByRole("button", { name: /Finch.*Add/ }));
    expect(giftingApi.allowance).toHaveBeenCalledWith(42, finch.person_id, { start_planning: true });
  });

  it("plans a suggested roster in one tap and collapses duplicate ideas", async () => {
    const user = userEvent.setup();
    const ideas = [...rollCall.ideas, { ...rollCall.ideas[0], id: 11 }];
    vi.mocked(giftingApi.rollCall).mockResolvedValue({ ...rollCall, ideas, roster: "suggested", people: [], suggested_people: rollCall.people.slice(1, 2) });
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

  it("includes the full date in the countdown name and keeps its title", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 13, 12));
    try {
      mount();
      const countdown = await screen.findByLabelText("12 sleeps to go, December 25");
      expect(countdown).toHaveAttribute("title", "Dec 25, 2026");
    } finally {
      vi.useRealTimers();
    }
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
