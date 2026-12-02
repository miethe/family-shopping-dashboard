import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { giftingApi, type RecipientGroup, type RecipientGroupsData } from "@/lib/api/gifting";
import { RecipientGroups } from "../RecipientGroups";

const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/lib/api/gifting", () => ({
  giftingApi: { recipientGroups: vi.fn(), createRecipientGroup: vi.fn() },
}));

const progress = { bought: 1, planned_count: 1, spent: "12.00", planned: "6.00" };
const own = {
  person_id: 1, person_name: "Viewer", photo_url: null, is_own: true, gifts: [],
  progress: null, count_target: null, money_target: null, covered: null,
};
const child = {
  ...own, person_id: 2, person_name: "Cedar", is_own: false,
  progress, count_target: 3, money_target: "50", covered: false,
  gifts: [{ id: 1, name: "Kite", url: null, image_url: null, price: "12", quantity: 1, state: "wrapped" as const }],
};
const kidGroup: RecipientGroup = {
  id: "kids", name: "Kids", shape: "per_person", is_kids: true, people: [own, child],
  progress, count_target: 3, money_target: "50", unit_count_target: 3, unit_money_target: "50",
  covered: 0, eligible: 1, fairness: null,
};
const data: RecipientGroupsData = {
  name: "Winter gathering", date: "2026-12-25", closed: false, budget_total: "200",
  total: progress, segments: [{ id: "kids", name: "Kids", spent: "12", planned: "6" }],
  groups: [kidGroup, {
    ...kidGroup, id: "pot", name: "Craft club", is_kids: false, shape: "shared_pot",
    people: [own], progress: null, count_target: null, money_target: null,
    unit_count_target: null, unit_money_target: null, eligible: null, covered: null,
  }], ungrouped: [],
  candidates: [{ id: 2, name: "Cedar", photo_url: null }],
};

function mount(view: "groups" | "budgets" | "new") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><RecipientGroups id={42} view={view} /></QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(giftingApi.recipientGroups).mockResolvedValue(data);
  vi.mocked(giftingApi.createRecipientGroup).mockResolvedValue(data);
});

describe("Recipient groups", () => {
  it("renders kids' pips, planned figures, thumbnails, and blank own meters", async () => {
    mount("groups");
    const kids = await screen.findByRole("region", { name: "Kids" });
    expect(within(kids).getByRole("img", { name: "Kite · Wrapped" })).toBeVisible();
    expect(within(kids).getByText("1 / 3")).toBeVisible();
    expect(within(kids).getByText("+1 planned")).toBeVisible();
    expect([...kids.querySelectorAll("i[data-state]")].map(pip => (pip as HTMLElement).dataset.state)).toEqual([
      "bought", "planned", "open",
    ]);
    expect(within(kids).getByText("Viewer").closest("li")).not.toHaveTextContent(/\d|\$|No plans/);
    const ownGroup = within(screen.getByRole("article", { name: "Craft club" }));
    expect(ownGroup.queryByText(/\$| bought|No plans/)).toBeNull();
    expect(screen.getByRole("link", { name: /View budgets/ })).toHaveAttribute("href", "/events/42/budgets");
  });

  it("expands a budget envelope and leaves the viewer's row and own-only summary blank", async () => {
    const user = userEvent.setup();
    mount("budgets");
    const kids = (await screen.findByRole("heading", { name: "Kids" })).closest("summary")!;
    expect(kids).toHaveTextContent("1 bought");
    await user.click(kids);
    expect(kids.parentElement).toHaveAttribute("open");
    expect(within(kids.parentElement!).getByText("Viewer").closest("li")).not.toHaveTextContent(/\d|\$|No plans/);
    expect(within(kids.parentElement!).getByText(/1 bought · \$12/)).toBeVisible();
    const personal = screen.getByRole("heading", { name: "Craft club" }).closest("summary");
    expect(personal).toHaveTextContent(/^Craft club\s*›$/);
    expect(giftingApi.recipientGroups).toHaveBeenCalledWith(42, "budgets");
  });

  it("posts the selected shape, cap and members and returns to the Groups screen", async () => {
    const user = userEvent.setup();
    mount("new");
    await user.type(await screen.findByLabelText("Group name"), "Book swap");
    await user.click(screen.getByRole("radio", { name: /Exchange/ }));
    await user.type(screen.getByLabelText("Gift count"), "1");
    await user.type(screen.getByLabelText("Price cap"), "25");
    await user.click(screen.getByRole("checkbox", { name: "Cedar" }));
    await user.click(screen.getByRole("button", { name: "Create group" }));
    expect(giftingApi.createRecipientGroup).toHaveBeenCalledWith(42, {
      name: "Book swap", shape: "exchange", count_target: 1, money_target: "25", member_ids: [2],
    });
    await waitFor(() => expect(push).toHaveBeenCalledWith("/events/42/groups"));
  });
});
