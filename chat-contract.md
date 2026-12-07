# Confetti local chat wire contract

POST /api/v1/gifting/chat/message (normal viewer authentication). JSON request:

```ts
type Message = {
  message: string
  occurrence_id?: number | null
  continuation?: string | null
  selection?: { occurrence_id?: number; person_id?: number; target?: number; create?: boolean }
}
type Reply = {
  reply: string
  preview: ActionPreview | null  // existing /gifting/actions preview shape, extended below
  followup: {
    kind: "occurrence" | "recipient" | "target" | "create_recipient"
    continuation: string
    options: { label: string; selection: NonNullable<Message["selection"]> }[]
  } | null
}
```

For typed follow-up POST again with the opaque continuation and the selected option; send
`message: ""` for a button or a nonnegative integer in `message` for an explicit gift target.
Keep each follow-up in its own client conversation and replace it with the server's latest response.
Preview and follow-up are mutually exclusive. No write happens through this endpoint.

Confirm through POST /api/v1/gifting/actions/confirm using exactly the preview's
`{request_id, action, preview_token}`. Retry with the identical body. Inspect through
GET /api/v1/gifting/actions/receipts/{receipt_id}, undo through POST to that URL plus /undo.

Additional action forms (existing save_idea and record_purchase remain supported):

- `{type:"plan_recipient", occurrence_id, person_id, target}`
- `{type:"create_recipient", occurrence_id, name, target}`
- `{type:"set_budget", occurrence_id, person_id, amount}` (USD decimal)
- `{type:"mark_bought", occurrence_id, person_id, placement_id, unit_price?}`

Show the supplied occurrence and recipient names, exact action values and any coverage
before allowing confirmation. For a planning/budget preview, `phase` may be null,
and `coverage.target_before` contains the previous explicit gift target or null.
A budget change leaves any unset target unset (`coverage.target` can be null).
`budget_before` is a decimal string or null. Mark-bought previews also include
`gift_name`, `gift_quantity`, and `unit_price_before`. Receipts for these non-gift changes
have null `gift_id` and `placement_id`.
