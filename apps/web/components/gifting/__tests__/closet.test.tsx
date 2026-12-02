import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ClosetData } from "@/lib/api/gifting";
import { ClosetContents } from "../PresentCloset";

const visibleGift = { id: 1, name: "Paint set", state: "to_buy", price: "12.45", quantity: 2, url: null, image_url: null } as const;
const data: ClosetData = {
  name: "Winter picnic",
  date: "2026-12-25",
  shelves: [
    { person_id: 3, person_name: "Bluebird", is_own: false, photo_url: null, gifts: [
      visibleGift,
      { ...visibleGift, id: 2, name: "Wooden puzzle", state: "wrapped", price: "30", quantity: 1 },
    ] },
    { person_id: 8, person_name: "Peregrine", is_own: true, photo_url: null, gifts: [] },
  ],
};

describe("Present Closet", () => {
  it("blanks both totals on the viewer’s own shelf and in the own-recipient grid", async () => {
    const user = userEvent.setup();
    render(<ClosetContents data={data} />);
    const ownShelf = within(screen.getByRole("region", { name: "Peregrine’s shelf" }));
    expect(ownShelf.getByText("Surprises for you stay hidden.")).toBeVisible();
    expect(ownShelf.queryByText(/\d gifts?|\$\d/)).toBeNull();
    const childShelf = within(screen.getByRole("region", { name: "Bluebird’s shelf" }));
    expect(childShelf.getByText("3 gifts · $54.90")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Photo grid" }));
    await user.selectOptions(screen.getByLabelText("People"), "8");
    expect(screen.getByText("Surprises for you stay hidden.")).toBeVisible();
    expect(screen.queryByText(/\d gifts?|\$\d/)).toBeNull();
    expect(screen.queryByText(/Paint set|Wooden puzzle/)).toBeNull();
  });

  it("keeps visible own gifts out of aggregate totals and filters", async () => {
    const user = userEvent.setup();
    const [child, own] = data.shelves;
    render(<ClosetContents data={{ ...data, shelves: [child, {
      ...own, gifts: [{ ...visibleGift, id: 3, name: "Received book", state: "given" }],
    }] }} />);
    expect(screen.getAllByText("3 gifts · $54.90")).toHaveLength(2);
    const ownShelf = within(screen.getByRole("region", { name: "Peregrine’s shelf" }));
    expect(ownShelf.getByText(/Received book/)).toBeVisible();
    expect(ownShelf.queryByText(/\d gifts?/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Wrapped" }));
    expect(screen.getByText("Wooden puzzle")).toBeVisible();
    expect(screen.queryByText(/Paint set|Received book/)).toBeNull();
    expect(ownShelf.getByText("Surprises for you stay hidden.")).toBeVisible();
  });

  it("filters the photo grid and opens the desktop present pane", async () => {
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockReturnValue({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() });
    try {
      const user = userEvent.setup();
      render(<ClosetContents data={data} />);
      await user.click(screen.getByRole("button", { name: "Photo grid" }));
      await user.selectOptions(screen.getByLabelText("State"), "wrapped");
      expect(screen.queryByText(/Paint set/)).toBeNull();
      await user.click(screen.getByRole("button", { name: /Wooden puzzle/ }));
      const pane = within(screen.getByRole("complementary", { name: "Present details" }));
      expect(pane.getByRole("heading", { name: "Wooden puzzle" })).toBeVisible();
      expect(pane.getByText("Wrapped", { exact: false })).toBeVisible();
      await user.click(pane.getByRole("button", { name: "Close present details" }));
      expect(pane.getByText("Select a present to see its details.")).toBeVisible();
    } finally {
      window.matchMedia = original;
    }
  });
});
