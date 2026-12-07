import { webcrypto } from "node:crypto";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiClient } from "@/lib/api/client";
import { giftingApi, type GiftingActionPreview, type RollCallData } from "@/lib/api/gifting";
import { setRecipientPreview, storeToken } from "@/lib/auth/storage";
import { AgentIntake } from "../AgentIntake";

const auth = vi.hoisted(() => ({ user: { id: 5 }, token: "synthetic-session", loading: false }));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => auth }));
vi.mock("@/lib/api/gifting", () => ({
  giftingApi: { previewAction: vi.fn(), confirmAction: vi.fn(), undoAction: vi.fn() },
}));

const data: RollCallData = {
  name: "Winter gathering", date: "2026-12-25", closed: false, roster: "planned",
  people: [{ person_id: 9, person_name: "Robin Sample", photo_url: null, is_child: false,
    group: null, bought: 0, ideas: 0, remaining: 1, target: 1 }],
  suggested_people: [], ideas: [],
};
const serverFields = {
  preview_token: `9999999999.${"a".repeat(64)}`,
  expires_at: "2099-12-07T17:00:00Z", occurrence_name: data.name, occurrence_date: data.date,
  recipient_name: "Robin Sample",
};
const receipt = { receipt_id: "receipt-1", request_id: "request-1", type: "record_purchase" as const,
  occurrence_id: 42, person_id: 9, gift_id: 100, placement_id: 200, status: "applied" as const };

const claims = (user = 5, person = 14) => ({
  viewer_person_id: person, bindings: [{ user_id: user, person_id: person, verified: true }],
});

function mount(value = data) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><AgentIntake id={42} data={value} /></QueryClientProvider>);
}

const sentence = "I bought a puzzle for Robin for $18";
const imported = '{"type":"save_idea","recipient":"Robin","name":"rain gauge","unit_price":"18.00"}';
const button = (name: string) => screen.getByRole("button", { name });

async function stage(user: ReturnType<typeof userEvent.setup>, input = sentence) {
  const field = await screen.findByLabelText("What should I add?");
  await waitFor(() => expect(field).toBeEnabled());
  await user.click(field);
  await user.paste(input);
  await user.click(button("Review"));
}

async function preview(user: ReturnType<typeof userEvent.setup>) {
  await user.click(button("Preview exact change"));
  return screen.findByLabelText("Server preview");
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("crypto", webcrypto);
  auth.user = { id: 5 };
  auth.token = "synthetic-session";
  storeToken(auth.token, 600);
  vi.spyOn(apiClient, "get").mockResolvedValue(claims());
  vi.mocked(giftingApi.previewAction).mockImplementation(async input => {
    const bought = input.action.type === "record_purchase";
    return {
      ...serverFields, request_id: input.request_id,
      action: { ...input.action, name: input.action.name.toUpperCase(), unit_price: "18.00" },
      phase: bought ? "bought" : "considering",
      coverage: { target: 1, bought_before: 0, bought_after: Number(bought), ideas_before: 0,
        ideas_after: Number(!bought), remaining_before: 1, remaining_after: Number(!bought) },
    };
  });
  vi.mocked(giftingApi.confirmAction).mockImplementation(async input => ({ ...receipt, type: input.action.type }));
  vi.mocked(giftingApi.undoAction).mockResolvedValue({ ...receipt, status: "undone" });
});

afterEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("event intake", () => {
  it("stages a sentence and cancels a server preview without a write", async () => {
    const user = userEvent.setup();
    mount();
    await stage(user);
    expect(screen.getByLabelText("Gift name")).toHaveValue("puzzle");
    await preview(user);
    await user.click(button("Cancel"));
    expect(screen.queryByLabelText("Server preview")).toBeNull();
    expect(giftingApi.confirmAction).not.toHaveBeenCalled();
    expect(giftingApi.undoAction).not.toHaveBeenCalled();
    expect(sessionStorage.length).toBe(0);
    expect(screen.getByRole("status")).toHaveTextContent("Cancelled. Nothing was added.");
  });

  it("keeps review and cancel available on LAN HTTP and disables confirmation", async () => {
    vi.stubGlobal("isSecureContext", false);
    vi.stubGlobal("crypto", { getRandomValues: webcrypto.getRandomValues.bind(webcrypto) });
    const user = userEvent.setup();
    mount();
    await stage(user);
    await preview(user);
    expect(screen.getByText(/Open the dashboard over HTTPS/)).toBeVisible();
    expect(button("Confirm once")).toBeDisabled();
    await user.click(button("Cancel"));
    expect(giftingApi.confirmAction).not.toHaveBeenCalled();
  });

  it.each(["throws", "drops the write"])("keeps the preview when session storage %s", async failure => {
    const user = userEvent.setup();
    mount();
    await stage(user);
    await preview(user);
    const write = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      if (failure === "throws") throw new DOMException("Blocked", "SecurityError");
    });
    await user.click(button("Confirm once"));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Allow site storage/);
    expect(giftingApi.confirmAction).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Retry confirmation" })).toBeNull();
    write.mockRestore();
    await user.click(button("Confirm once"));
    await waitFor(() => expect(button("Undo")).toBeEnabled());
    expect(giftingApi.confirmAction).toHaveBeenCalledTimes(1);
  });

  it("reviews server values for an imported idea, invalidates on edit, then confirms and undoes after reload", async () => {
    const user = userEvent.setup();
    const view = mount();
    await stage(user, imported);
    expect(giftingApi.previewAction).not.toHaveBeenCalled();
    const review = await preview(user);
    expect(review).toHaveTextContent("RAIN GAUGE");
    expect(review).toHaveTextContent("Robin Sample · Winter gathering");
    expect(review).toHaveTextContent("USD 18.00 per unit");
    expect(review).toHaveTextContent("0 bought → 0; 0 ideas → 1; 1 remaining → 1");
    await user.clear(screen.getByLabelText("Quantity"));
    await user.type(screen.getByLabelText("Quantity"), "2");
    expect(screen.queryByRole("button", { name: "Confirm once" })).toBeNull();
    await preview(user);
    await user.click(button("Confirm once"));
    expect(await screen.findByText(/saved as an idea for Robin Sample/)).toBeVisible();
    const [sent] = vi.mocked(giftingApi.confirmAction).mock.calls[0];
    expect(sent).toMatchObject({ action: { name: "RAIN GAUGE", quantity: 2, unit_price: "18.00", type: "save_idea" } });
    expect(sent.request_id).not.toBe(vi.mocked(giftingApi.previewAction).mock.calls[0][0].request_id);
    const cache = sessionStorage.getItem("confetti-action-v1:42");
    expect(cache).toBeTruthy();
    expect(cache).not.toContain("RAIN GAUGE");
    view.unmount();
    mount();
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    expect(await screen.findByText("The intake change was undone.")).toBeVisible();
    expect(giftingApi.undoAction).toHaveBeenCalledWith("receipt-1");
  });

  it("recovers a lost reply across refresh and a temporary 409 with the identical confirmation", async () => {
    vi.mocked(giftingApi.confirmAction)
      .mockRejectedValueOnce(new Error("lost response"))
      .mockRejectedValueOnce(new ApiError("GIFTING_ACTION_RETRYABLE", "Temporarily busy", 409));
    const user = userEvent.setup();
    const view = mount();
    await stage(user);
    expect(await preview(user)).toHaveTextContent("0 bought → 1; 0 ideas → 0; 1 remaining → 0");
    await user.click(button("Confirm once"));
    await screen.findByText(/Confirmation couldn’t be verified/);
    const stored = sessionStorage.getItem("confetti-action-v1:42");
    expect(stored).toBeTruthy();
    expect(stored).not.toContain("PUZZLE");
    view.unmount();
    const replayView = mount();
    const retry = await screen.findByRole("button", { name: "Retry confirmation" });
    expect(giftingApi.confirmAction).toHaveBeenCalledTimes(1);
    await user.click(retry);
    await screen.findByText(/Confirmation couldn’t be verified/);
    replayView.unmount();
    mount();
    await user.click(await screen.findByRole("button", { name: "Retry confirmation" }));
    await waitFor(() => expect(button("Undo")).toBeEnabled());
    await user.click(button("Undo"));
    expect(await screen.findByText("The intake change was undone.")).toBeVisible();
    const confirmations = vi.mocked(giftingApi.confirmAction).mock.calls;
    expect(confirmations).toEqual([confirmations[0], confirmations[0], confirmations[0]]);
    expect(giftingApi.undoAction).toHaveBeenCalledWith("receipt-1");
  });

  it.each(["binding", "account", "recipient preview"])("hides another viewer’s recovery after %s change", async change => {
    const user = userEvent.setup();
    const view = mount();
    await stage(user);
    await preview(user);
    await user.click(button("Confirm once"));
    await screen.findByText(/recorded as bought for Robin Sample/);
    view.unmount();
    if (change === "binding") vi.mocked(apiClient.get).mockResolvedValue(claims(5, 15));
    if (change === "account") {
      auth.user = { id: 6 };
      auth.token = "other-synthetic-session";
      storeToken(auth.token, 600);
      vi.mocked(apiClient.get).mockResolvedValue(claims(6, 15));
    }
    if (change === "recipient preview") {
      setRecipientPreview({ accessToken: "synthetic-preview", personName: "Other", expiresAt: Date.now() + 600_000 });
    }
    mount();
    if (change === "recipient preview") await screen.findByText(/Exit recipient preview/);
    else await waitFor(() => expect(screen.getByLabelText("What should I add?")).toBeEnabled());
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    expect(screen.queryByText(/PUZZLE/)).toBeNull();
  });

  it("rechecks the actual binding before sending a confirmation", async () => {
    const user = userEvent.setup();
    mount();
    await stage(user);
    await preview(user);
    vi.mocked(apiClient.get).mockResolvedValue(claims(5, 15));
    await user.click(button("Confirm once"));
    await waitFor(() => expect(screen.queryByLabelText("Server preview")).toBeNull());
    expect(giftingApi.confirmAction).not.toHaveBeenCalled();
  });

  it("ignores a late preview when the proposal changes mid-request", async () => {
    const implementation = vi.mocked(giftingApi.previewAction).getMockImplementation()!;
    let resolve!: (result: GiftingActionPreview) => void;
    let result!: GiftingActionPreview;
    vi.mocked(giftingApi.previewAction).mockImplementationOnce(async input => {
      result = await implementation(input);
      return new Promise(done => { resolve = done; });
    });
    const user = userEvent.setup();
    mount();
    await stage(user);
    await user.click(button("Preview exact change"));
    await waitFor(() => expect(resolve).toBeDefined());
    await user.clear(screen.getByLabelText("Gift name"));
    await user.type(screen.getByLabelText("Gift name"), "kite");
    await act(async () => resolve(result));
    expect(screen.getByLabelText("Gift name")).toHaveValue("kite");
    expect(screen.queryByLabelText("Server preview")).toBeNull();
  });

  it("requires explicit selection for ambiguous names including suggested people", async () => {
    const ambiguous = { ...data, suggested_people: [{ ...data.people[0], person_id: 10, person_name: "Robin Another" }] };
    const user = userEvent.setup();
    mount(ambiguous);
    await stage(user);
    expect(screen.getByRole("alert")).toHaveTextContent("Several people have that name");
    expect(button("Preview exact change")).toBeDisabled();
    await user.selectOptions(screen.getByLabelText("Recipient"), "9");
    expect(button("Preview exact change")).toBeEnabled();
  });

  it("surfaces service conflicts and requires a fresh preview after a stale confirmation", async () => {
    vi.mocked(giftingApi.previewAction).mockRejectedValueOnce(new ApiError("CONFLICT", "That gift is already recorded for this recipient", 409));
    vi.mocked(giftingApi.confirmAction).mockRejectedValueOnce(new ApiError("CONFLICT", "The preview expired or changed. Preview again.", 409));
    const user = userEvent.setup();
    mount();
    await stage(user);
    await user.click(button("Preview exact change"));
    expect(await screen.findByRole("alert")).toHaveTextContent("already recorded");
    await user.clear(screen.getByLabelText("Gift name"));
    await user.type(screen.getByLabelText("Gift name"), "A different puzzle");
    await preview(user);
    await user.click(button("Confirm once"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Preview again.");
    expect(screen.queryByRole("button", { name: "Retry confirmation" })).toBeNull();
    expect(button("Preview exact change")).toBeEnabled();
  });

  it("keeps a confirmation queued when the viewer check returns a terminal-looking error", async () => {
    const user = userEvent.setup();
    mount();
    await stage(user);
    await preview(user);
    vi.mocked(apiClient.get).mockRejectedValueOnce(new ApiError("NOT_FOUND", "Viewer check failed", 404));
    await user.click(button("Confirm once"));
    await screen.findByText(/Confirmation couldn’t be verified/);
    expect(giftingApi.confirmAction).not.toHaveBeenCalled();
    await user.click(button("Retry confirmation"));
    await screen.findByRole("button", { name: "Undo" });
    expect(giftingApi.confirmAction).toHaveBeenCalledTimes(1);
  });

  it("keeps the receipt when the service declines to undo a changed gift", async () => {
    const user = userEvent.setup();
    mount();
    await stage(user);
    await preview(user);
    await user.click(button("Confirm once"));
    await screen.findByText(/recorded as bought/);
    vi.mocked(giftingApi.undoAction).mockRejectedValueOnce(
      new ApiError("CONFLICT", "This gift changed after the action and could not be undone", 409),
    );
    await user.click(button("Undo"));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be undone");
    expect(button("Undo")).toBeEnabled();
  });

  it("keeps Undo available after a temporary 409 and retries the same receipt", async () => {
    const user = userEvent.setup();
    mount();
    await stage(user);
    await preview(user);
    await user.click(button("Confirm once"));
    vi.mocked(giftingApi.undoAction).mockRejectedValueOnce(
      new ApiError("GIFTING_ACTION_RETRYABLE", "Temporarily busy", 409),
    );
    await waitFor(() => expect(button("Undo")).toBeEnabled());
    await user.click(button("Undo"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Temporarily busy");
    await user.click(button("Undo"));
    expect(await screen.findByText("The intake change was undone.")).toBeVisible();
    expect(vi.mocked(giftingApi.undoAction).mock.calls).toEqual([["receipt-1"], ["receipt-1"]]);
  });

  it("blocks preview for a closed event", async () => {
    mount({ ...data, closed: true });
    await screen.findByText(/Reopen this event/);
    expect(button("Review")).toBeDisabled();
    expect(giftingApi.previewAction).not.toHaveBeenCalled();
  });

  it("does not stage group goals or compound requests", async () => {
    const user = userEvent.setup();
    mount();
    await stage(user, "We need teacher gifts and Robin needs a puzzle");
    expect(screen.getByRole("alert")).toHaveTextContent("one simple idea or purchase");
    expect(screen.queryByLabelText("Editable preview")).toBeNull();
    expect(giftingApi.previewAction).not.toHaveBeenCalled();
  });
});
