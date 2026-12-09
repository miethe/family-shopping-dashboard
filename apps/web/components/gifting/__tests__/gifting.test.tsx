import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  giftingApi,
  type Occurrence,
  type PersonShelf,
  type YearBudget,
} from "@/lib/api/gifting";
import { EventHome } from "../EventHome";
import { EventOccurrence, AllowanceForm } from "../EventOccurrence";
import { PersonShelves } from "../PersonShelves";
import { CaptureDrawer } from "../CaptureDrawer";
import { EventBudgets } from "../EventBudgets";
import { StoreLink } from "../shared";

const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/hooks/usePersonBindings", () => ({ usePersonBindings: () => ({ data: { viewer_person_id: 2 } }) }));
vi.mock("@/hooks/usePersons", () => ({
  usePersons: () => ({ data: { items: [{ id: 1, display_name: "Wren" }] } }),
}));
vi.mock("@/hooks/useOccasions", () => ({
  useOccasions: () => ({ data: { items: [] } }),
}));
vi.mock("@/lib/api/gifting", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/gifting")>()),
  giftingApi: {
    occurrences: vi.fn(),
    occurrence: vi.fn(),
    person: vi.fn(),
    budgets: vi.fn(),
    capture: vi.fn(),
    allowance: vi.fn(),
    phase: vi.fn(),
    place: vi.fn(),
    close: vi.fn(),
    ideas: vi.fn(),
  },
}));
const totals = {
  spent: "40.00",
  planned: "70.00",
  purchased_count: 1,
  unknown_prices: 0,
  phases: { considering: 1, bought: 1, in_hand: 0, given: 0 },
};
const gift = {
  id: 1,
  name: "Tea set",
  url: "https://example.com/tea",
  price: "40.00",
  placement_id: 1,
  phase: "bought" as const,
  quantity: 1,
};
const event: Occurrence = {
  ...totals,
  id: 1,
  occasion_id: 1,
  name: "Winter gathering",
  date: "2099-12-25",
  closed: false,
  budget_total: "180",
  allocated: "100",
  remaining_money: "140",
  envelopes: [
    {
      ...totals,
      id: "env-public-a",
      person_id: 1,
      person_name: "Wren",
      money_allowance: "100",
      count_allowance: 2,
      remaining_money: "60",
      remaining_count: 1,
      gifts: [gift],
    },
  ],
};
const person: PersonShelf = {
  id: 1,
  name: "Wren",
  interests: ["Reading"],
  ideas: [
    { ...gift, id: 2, name: "Scarf", placement_id: null, phase: "considering" },
  ],
  wishlist: [gift],
  past_gifts: [{ ...gift, phase: "given" }],
  occasions: [event],
};
function mount(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>{node}</QueryClientProvider>,
  );
}
beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(giftingApi.occurrences).mockResolvedValue([event]);
  vi.mocked(giftingApi.occurrence).mockResolvedValue(event);
  vi.mocked(giftingApi.person).mockResolvedValue(person);
  vi.mocked(giftingApi.allowance).mockResolvedValue(event);
  vi.mocked(giftingApi.capture).mockResolvedValue(gift);
  vi.mocked(giftingApi.budgets).mockResolvedValue({
    ...totals,
    year: 2026,
    allocated: "100",
    budget_total: "180",
    events: [
      {
        ...totals,
        occasion_id: 1,
        name: event.name,
        budget_total: "180",
        allocated: "100",
        occurrences: [event],
      },
    ],
  } as YearBudget);
});
describe("Event gifting screens", () => {
  it("shows upcoming events first and opens the calendar", async () => {
    const user = userEvent.setup();
    mount(<EventHome />);
    expect(
      await screen.findByRole("heading", { name: "Winter gathering" }),
    ).toBeVisible();
    expect(
      screen.getByRole("link", { name: /Winter gathering/ }),
    ).toHaveAttribute("href", "/events/1/who");
    await user.click(screen.getByRole("button", { name: "Calendar view" }));
    expect(screen.getByRole("tab", { name: "Upcoming" })).toHaveAttribute("aria-selected", "true");
    await user.click(screen.getByRole("tab", { name: "Upcoming" }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "Calendar view" })).toHaveFocus();
  });
  it("returns focus after switching calendar views with reduced motion", async () => {
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({ matches: query.includes("reduced-motion"), media: query, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    try {
      vi.mocked(giftingApi.occurrences).mockResolvedValue([{ ...event, date: `${new Date().getFullYear() + 1}-01-12` }]);
      const user = userEvent.setup();
      mount(<EventHome />);
      await screen.findByRole("heading", { name: "Winter gathering" });
      await user.click(screen.getByRole("button", { name: "Calendar view" }));
      await user.click(screen.getByRole("tab", { name: "Season" }));
      await user.click(screen.getByRole("tab", { name: "Upcoming" }));
      const panel = document.querySelector("#calendar-panel")!;
      expect(within(panel as HTMLElement).getAllByRole("link", { name: /Winter gathering/ })).toHaveLength(1);
      await user.keyboard("{Escape}");
      expect(screen.getByRole("button", { name: "Calendar view" })).toHaveFocus();
      await waitFor(() => expect(document.querySelector("#calendar-panel")).not.toBeInTheDocument());
    } finally { window.matchMedia = original; }
  });
  it("changes a gift phase through its recipient envelope", async () => {
    const user = userEvent.setup();
    mount(<EventOccurrence id={1} />);
    const select = await screen.findByRole("combobox", {
      name: "Phase for Tea set",
    });
    await user.selectOptions(select, "given");
    await waitFor(() =>
      expect(giftingApi.phase).toHaveBeenCalledWith(1, "given"),
    );
    expect(screen.getByText("1 gifts remaining")).toBeVisible();
  });
  it("keeps zero allowance distinct from an unset allowance", async () => {
    const user = userEvent.setup();
    mount(<AllowanceForm occurrence={event} personId={1} />);
    await user.type(screen.getByLabelText("Gift count allowance"), "0");
    await user.click(screen.getByRole("button", { name: "Save allowance" }));
    await waitFor(() =>
      expect(giftingApi.allowance).toHaveBeenCalledWith(1, 1, {
        money_allowance: null,
        count_allowance: 0,
      }),
    );
  });
  it("shows the plan overage and previews allowance changes without blocking save", async () => {
    const user = userEvent.setup();
    const overBudget = { ...event, allocated: "250", allowance_over_budget: "70" };
    vi.mocked(giftingApi.occurrence).mockResolvedValue(overBudget);
    mount(<EventOccurrence id={1} />);
    const warnings = await screen.findAllByText("Allowances are $70.00 over the $180.00 budget");
    expect(warnings.find((warning) => !warning.closest("details"))).toBeVisible();
    await user.click(screen.getByText("Edit allowance"));
    const amount = screen.getByLabelText("Money allowance");
    await user.clear(amount);
    await user.type(amount, "150");
    expect(screen.getByText("Allowances are $120.00 over the $180.00 budget")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save allowance" }));
    expect(giftingApi.allowance).toHaveBeenCalledWith(1, 1, {
      money_allowance: "150",
      count_allowance: 2,
    });
  });
  it("requires confirmation with visible counts before closing and allows cancellation", async () => {
    const user = userEvent.setup();
    const outstanding = { ...event, gifts_not_given: 3, people_without_bought_gifts: 2 };
    vi.mocked(giftingApi.occurrence).mockResolvedValue(outstanding);
    vi.mocked(giftingApi.close).mockResolvedValue({ ...outstanding, closed: true });
    mount(<EventOccurrence id={1} />);
    await user.click(await screen.findByRole("button", { name: "Close event" }));
    const dialog = screen.getByRole("dialog", { name: "Close this event?" });
    expect(within(dialog).getByText("3 gifts not given yet, 2 people with nothing bought.")).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(giftingApi.close).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Close event" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close event" }));
    expect(giftingApi.close).toHaveBeenCalledWith(1, true);
  });
  it("allows every person section to collapse and keeps store links", async () => {
    const user = userEvent.setup();
    mount(<PersonShelves id={1} />);
    const title = await screen.findByText("Wishlist", { selector: "summary" });
    expect(title.closest("details")).toHaveAttribute("open");
    await user.click(title);
    expect(title.closest("details")).not.toHaveAttribute("open");
    expect(
      screen
        .getByText("Past gifts", { selector: "summary" })
        .closest("details"),
    ).not.toHaveAttribute("open");
    expect(
      screen.getAllByRole("link", { name: "Open link ↗" }).length,
    ).toBeGreaterThan(0);
  });
  it("saves a compact drawer capture and opens Ideas", async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    mount(<CaptureDrawer isOpen onClose={close} />);
    const drawer = screen.getByRole("dialog");
    await user.type(within(drawer).getByLabelText(/Gift name/), "Demo scarf");
    await user.type(
      within(drawer).getByLabelText(/Source link/),
      "https://example.com/scarf",
    );
    await user.selectOptions(within(drawer).getByLabelText("Recipient"), "1");
    await user.click(within(drawer).getByRole("button", { name: "Save idea" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/ideas"));
    expect(giftingApi.capture).toHaveBeenCalledWith({
      name: "Demo scarf",
      url: "https://example.com/scarf",
      person_id: 1,
      kind: "ideas",
    });
    expect(close).toHaveBeenCalled();
  });
  it("groups budgets by event with recipient money and count caps", async () => {
    mount(<EventBudgets />);
    expect(
      await screen.findByRole("heading", { name: "Winter gathering" }),
    ).toBeVisible();
    expect(screen.getByText("2 gifts maximum · 1 remaining")).toBeVisible();
  });
  it("reports a failed request and retries", async () => {
    vi.mocked(giftingApi.occurrences).mockRejectedValueOnce(
      new Error("Offline"),
    );
    const user = userEvent.setup();
    mount(<EventHome />);
    expect(await screen.findByRole("alert")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("heading", { name: "Winter gathering" }),
    ).toBeVisible();
  });
  it("does not render unsafe legacy store links", () => {
    mount(<StoreLink url="javascript:alert(1)" />);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });
});

it("blanks the viewer's own receipt budget and gift counts", async () => {
  const own = {
    ...event.envelopes[0],
    id: "env-public-b", person_id: 42, person_name: "Synthetic viewer", is_own: true,
    money_allowance: "0", count_allowance: 0, spent: "0", remaining_money: "0",
    remaining_count: 0, purchased_count: 0, gifts: [],
  };
  vi.mocked(giftingApi.budgets).mockResolvedValue({
    ...totals, year: 2026, allocated: "100", budget_total: "180",
    events: [{ ...totals, occasion_id: 1, name: "Winter gathering", allocated: "100",
      budget_total: "180", occurrences: [{ ...event, envelopes: [...event.envelopes, own] }] }],
  });
  mount(<EventBudgets />);
  const viewer = await screen.findByRole("heading", { name: "Synthetic viewer" });
  expect(viewer.closest("article")).toHaveTextContent(/^Synthetic viewer$/);
  expect(screen.getByText("$40.00 bought · $60.00 remaining")).toBeVisible();
  expect(screen.getByText("2 gifts maximum · 1 remaining")).toBeVisible();
});
