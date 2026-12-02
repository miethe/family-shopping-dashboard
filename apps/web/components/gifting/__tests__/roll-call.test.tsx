import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { giftingApi, type RollCallData } from "@/lib/api/gifting";
import { WhoNeedsGifts } from "../WhoNeedsGifts";

vi.mock("@/lib/api/gifting", () => ({
  giftingApi: { rollCall: vi.fn(), match: vi.fn(), undoMatch: vi.fn() },
}));

const rollCall: RollCallData = {
  name: "Winter gathering",
  date: "2026-12-25",
  closed: false,
  people: [
    { person_id: 3, person_name: "Bluebird", photo_url: null, is_child: true, target: 4, bought: 1, ideas: 1, remaining: 3 },
    { person_id: 4, person_name: "Finch", photo_url: null, is_child: false, target: 1, bought: 0, ideas: 0, remaining: 1 },
    { person_id: 5, person_name: "Heron", photo_url: null, is_child: false, target: 1, bought: 1, ideas: 0, remaining: 0 },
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
    const list = await screen.findByRole("region", { name: "Gift roll call" });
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
    expect(within(list).queryByText("Surprises for you stay hidden.")).toBeNull();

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
