import { afterEach, expect, it, vi } from "vitest";
import { giftingApi, type GiftingActionRequest } from "../gifting";
import { storeToken } from "@/lib/auth/storage";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
});

it("posts preview, canonical confirmation and receipt undo through the signed-in transport", async () => {
  storeToken("synthetic-human-session", 600);
  const request: GiftingActionRequest = {
    request_id: "00000000-0000-4000-8000-000000000001",
    action: { type: "record_purchase", occurrence_id: 4, person_id: 5, name: "rain gauge",
      quantity: 1, unit_price: "18", currency: "USD" },
  };
  const normalized = { ...request, action: { ...request.action, unit_price: "18.00" }, preview_token: "signed-preview" };
  const preview = { ...normalized, recipient_name: "Robin", occurrence_name: "Winter gathering" };
  const receipt = { receipt_id: "00000000-0000-4000-8000-000000000002", status: "applied" };
  const fetchMock = vi.fn();
  for (const body of [preview, receipt, receipt, { ...receipt, status: "undone" }]) {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify(body), { status: 200 }));
  }
  vi.stubGlobal("fetch", fetchMock);

  const review = await giftingApi.previewAction(request);
  const applied = await giftingApi.confirmAction(review);
  await expect(giftingApi.confirmAction(review)).resolves.toEqual(applied);
  await expect(giftingApi.undoAction(applied.receipt_id)).resolves.toMatchObject({ status: "undone" });
  expect(fetchMock.mock.calls.map(([url]) => new URL(url).pathname)).toEqual([
    "/api/v1/gifting/actions/preview", "/api/v1/gifting/actions/confirm", "/api/v1/gifting/actions/confirm",
    `/api/v1/gifting/actions/receipts/${receipt.receipt_id}/undo`,
  ]);
  expect(fetchMock.mock.calls.map(([, options]) => options.body)).toEqual([
    JSON.stringify(request), JSON.stringify(normalized), JSON.stringify(normalized), undefined,
  ]);
  for (const [, options] of fetchMock.mock.calls) {
    expect(options).toMatchObject({
      method: "POST", cache: "no-store", headers: { Authorization: "Bearer synthetic-human-session" },
    });
  }
});
