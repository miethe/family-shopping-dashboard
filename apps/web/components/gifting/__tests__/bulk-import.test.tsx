import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { giftingApi } from "@/lib/api/gifting";
import type { ImportReceipt, ImportSummary } from "@/lib/api/gifting";
import { BulkImport } from "../BulkImport";

vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: null, token: null, loading: false }) }));
vi.mock("@/lib/api/gifting", () => ({
  giftingApi: {
    occurrences: vi.fn(), rollCall: vi.fn(), recipientGroups: vi.fn(), previewImport: vi.fn(), confirmImport: vi.fn(),
  },
}));

// Synthetic people and note only.
const LIST = `Holiday list
Nana - candle/puzzle, glasses holder
Grandpa - runner?
Sam and Jordan
Casey - frother and glass cups, still need syrups
Pat's kids -
Robin - toy set
Quinn - basketball goal,

Loose gift line with no person`;

const person = (id: number, name: string) => ({
  person_id: id, person_name: name, photo_url: null, is_child: false, group: null, bought: 0, ideas: 0, remaining: 1, target: 1,
});
const summary: ImportSummary = {
  occurrence_id: 9, occurrence_name: "Christmas", people_created: 2, people_matched: 3, recipients_planned: 5,
  gifts_created: 7, gifts_skipped: 1, groups_created: ["Pat's kids"], groups_extended: [], skipped: [
    { key: "row1", person_name: "Nana Example", gift_name: "candle", reason: "Already recorded for this person" },
  ],
  rows: [{ key: "row1", person_id: 1, person_name: "Nana Example", person: "matched", group: null, planned: true, gifts_created: 1, gifts_skipped: 1 }],
};
const receipt: ImportReceipt = { receipt_id: "r1", request_id: "q", replayed: false, summary };

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><BulkImport /></QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(giftingApi.occurrences).mockResolvedValue([
    { id: 3, name: "Spring picnic", date: "2027-04-01", closed: false },
    { id: 9, name: "Christmas", date: "2999-12-25", closed: false },
  ] as never);
  vi.mocked(giftingApi.rollCall).mockResolvedValue({
    name: "Christmas", date: "2999-12-25", closed: false, roster: "planned", ideas: [],
    people: [person(1, "Nana Example"), person(2, "Robin Example"), person(3, "Casey Example"), person(4, "Sam Sample"), person(5, "Samantha Sample")],
    suggested_people: [],
  });
  vi.mocked(giftingApi.recipientGroups).mockResolvedValue({ groups: [{ name: "Kids" }] } as never);
  vi.mocked(giftingApi.previewImport).mockImplementation(async () => ({ ok: true, problems: [], summary }));
  vi.mocked(giftingApi.confirmImport).mockResolvedValue(receipt);
});

async function reviewed() {
  const user = userEvent.setup();
  mount();
  const select = await screen.findByRole("combobox", { name: "Event to import into" });
  await waitFor(() => expect(select).toHaveValue("9"));
  await waitFor(() => expect(giftingApi.rollCall).toHaveBeenCalledWith(9));
  fireEvent.change(screen.getByRole("textbox", { name: "Pasted list" }), { target: { value: LIST } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Review the list" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Review the list" }));
  return user;
}

async function resolveDecisions(user: ReturnType<typeof userEvent.setup>) {
  const pair = screen.getByRole("group", { name: "Decide about Sam and Jordan" });
  await user.click(within(pair).getByRole("button", { name: "Two people" }));
  await user.click(within(screen.getByRole("group", { name: "Decide about Pat's kids" })).getByRole("button", { name: "Group heading" }));
  const samChoice = screen.getByRole("combobox", { name: "Person for Sam" });
  expect(samChoice).toHaveValue("unset");
  await user.selectOptions(samChoice, "existing:4");
  const loose = within(screen.getByTestId("orphans"));
  await user.click(loose.getByRole("button", { name: "Discard" }));
}

describe("Bulk import page", () => {
  it("defaults to the Christmas event and shows the parsed rows for review before anything is written", async () => {
    await reviewed();
    expect(await screen.findByRole("heading", { name: "2. Review and correct" })).toBeVisible();
    expect(screen.getByRole("textbox", { name: "Gift 1 for Nana" })).toHaveValue("candle");
    expect(screen.getByRole("textbox", { name: "Gift 2 for Nana" })).toHaveValue("puzzle");
    expect(screen.getByRole("combobox", { name: "Person for Nana" })).toHaveValue("existing:1");
    expect(screen.getByRole("combobox", { name: "Person for Quinn" })).toHaveValue("new");
    expect(screen.getByRole("combobox", { name: "Status of syrups" })).toHaveValue("to_buy");
    expect(screen.getByRole("combobox", { name: "Status of frother and glass cups" })).toHaveValue("bought");
    expect(screen.getByText("Marked with a question mark, so kept as an idea.")).toBeVisible();
    expect(screen.getByText(/Treated the first line, “Holiday list”, as a title/)).toBeVisible();
    expect(giftingApi.confirmImport).not.toHaveBeenCalled();
    expect(giftingApi.previewImport).not.toHaveBeenCalled();
  });

  it("will not check or confirm until every decision, ambiguous match and loose line is settled", async () => {
    const user = await reviewed();
    await user.click(await screen.findByRole("button", { name: "Check the batch" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/shared recipient or two people/);
    expect(alert).toHaveTextContent(/group heading or a recipient/);
    expect(alert).toHaveTextContent(/loose gift line/);
    expect(screen.getByRole("button", { name: "Confirm import" })).toBeDisabled();
    expect(giftingApi.previewImport).not.toHaveBeenCalled();
  });

  it("sends one reviewed request and ends on a summary", async () => {
    const user = await reviewed();
    await resolveDecisions(user);
    await user.selectOptions(screen.getByRole("combobox", { name: "Status of runner" }), "bought");
    await user.click(screen.getByRole("button", { name: "Check the batch" }));
    expect(await screen.findByRole("status")).toHaveTextContent(/Everything is written together or not at all/);
    expect(giftingApi.previewImport).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Confirm import" }));
    expect(await screen.findByTestId("import-summary")).toHaveTextContent("Imported into Christmas");
    expect(giftingApi.confirmImport).toHaveBeenCalledTimes(1);
    const body = vi.mocked(giftingApi.confirmImport).mock.calls[0][0];
    expect(body.occurrence_id).toBe(9);
    const byName = Object.fromEntries(body.rows.map(row => [row.person.mode === "new" ? row.person.name : `#${row.person.person_id}`, row]));
    expect(byName["#1"].gifts.map(gift => gift.name)).toEqual(["candle", "puzzle", "glasses holder"]);
    expect(byName["#3"].gifts.map(gift => [gift.name, gift.status])).toEqual([["frother and glass cups", "bought"], ["syrups", "to_buy"]]);
    expect(byName["Quinn"].group).toBe("Pat's kids");
    expect(byName["Robin"] ?? byName["#2"]).toMatchObject({ group: "Pat's kids" });
    expect(byName["Jordan"].person).toEqual({ mode: "new", name: "Jordan", allow_duplicate: false });
    expect(screen.getByText("Already recorded for this person", { exact: false })).toBeVisible();
    expect(screen.getByRole("link", { name: "Open the roll call" })).toHaveAttribute("href", "/events/9/who");
  });

  it("assigns a group and a status to several rows at once", async () => {
    const user = await reviewed();
    await user.click(await screen.findByRole("checkbox", { name: "Select Nana" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Grandpa" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Group for the selected rows" }), { target: { value: "Grandparents" } });
    await user.click(screen.getByRole("button", { name: "Put selected in group" }));
    expect(screen.getByRole("combobox", { name: "Group for Nana" })).toHaveValue("Grandparents");
    expect(screen.getByRole("combobox", { name: "Group for Grandpa" })).toHaveValue("Grandparents");
    expect(screen.getByRole("combobox", { name: "Group for Casey" })).toHaveValue("");
    await user.selectOptions(screen.getByRole("combobox", { name: "Status for gifts" }), "wrapped");
    await user.click(screen.getByRole("button", { name: /Set gifts to Wrapped \(selected rows\)/ }));
    expect(screen.getByRole("combobox", { name: "Status of candle" })).toHaveValue("wrapped");
    expect(screen.getByRole("combobox", { name: "Status of syrups" })).toHaveValue("to_buy");
  });

  it("ignores a double click and retries a failed confirm with the same request id", async () => {
    const user = await reviewed();
    await resolveDecisions(user);
    await user.click(screen.getByRole("button", { name: "Check the batch" }));
    await screen.findByRole("status");
    let release: (value: ImportReceipt) => void = () => {};
    vi.mocked(giftingApi.confirmImport)
      .mockRejectedValueOnce(new Error("network down"))
      .mockImplementationOnce(() => new Promise<ImportReceipt>(resolve => { release = resolve; }));
    const confirm = screen.getByRole("button", { name: "Confirm import" });
    await user.click(confirm);
    expect(await screen.findByText(/network down/)).toBeVisible();
    expect(screen.getByText(/Nothing was partly saved/)).toBeVisible();
    await user.dblClick(screen.getByRole("button", { name: "Confirm import" }));
    expect(giftingApi.confirmImport).toHaveBeenCalledTimes(2);
    const [first, second] = vi.mocked(giftingApi.confirmImport).mock.calls.map(call => call[0].request_id);
    expect(second).toBe(first);
    release(receipt);
    expect(await screen.findByTestId("import-summary")).toBeVisible();
  });

  it("uses a new request id once the reviewer changes anything", async () => {
    const user = await reviewed();
    await resolveDecisions(user);
    await user.click(screen.getByRole("button", { name: "Check the batch" }));
    await screen.findByRole("status");
    await user.click(screen.getByRole("button", { name: "Check the batch" }));
    await waitFor(() => expect(giftingApi.previewImport).toHaveBeenCalledTimes(2));
    await user.type(screen.getByRole("textbox", { name: "Gift 1 for Nana" }), "s");
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByRole("button", { name: "Confirm import" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Check the batch" }));
    await waitFor(() => expect(giftingApi.previewImport).toHaveBeenCalledTimes(3));
    const ids = vi.mocked(giftingApi.previewImport).mock.calls.map(call => call[0].request_id);
    expect(ids[0]).toBe(ids[1]);
    expect(ids[2]).not.toBe(ids[1]);
  });

  it("shows server problems and keeps confirm closed", async () => {
    vi.mocked(giftingApi.previewImport).mockResolvedValue({ ok: false, problems: [{ key: "row3", message: "Reopen the event to change its gifts" }], summary: null });
    const user = await reviewed();
    await resolveDecisions(user);
    await user.click(screen.getByRole("button", { name: "Check the batch" }));
    expect(await screen.findByText("Reopen the event to change its gifts")).toBeVisible();
    expect(screen.getByRole("button", { name: "Confirm import" })).toBeDisabled();
  });
});
