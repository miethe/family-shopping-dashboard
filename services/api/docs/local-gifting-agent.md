---
title: Confetti chat and local agent pairing
---

# Confetti chat and local agent pairing

## On your phone

Sign in to Confetti with your own account on the household network. On the web
dashboard, open **Chat with Confetti**. In the existing iPhone app, sign in with
Apple, open **More → Budget**, then select **Home → Chat with Confetti** in the
web navigation. Type a message or use keyboard dictation. For example:

- “Who still needs gifts?”
- “Plan gifts for Robin.” Choose the event or recipient if asked, then give
  an explicit number of gifts.
- “Add recipient Taylor.” Choose **Add Taylor**, then give a target.
- “Save idea puzzle for Taylor.”
- “Bought puzzle for Taylor for $18.”
- “Set the budget for Taylor to $30.”

The reviewed card names the event, recipient, and change. Confirm it to apply
the change. Use the receipt's **Undo** while the relevant records still match.
An idea leaves the gap unchanged. A purchase that matches one visible idea
marks that item bought. The app asks you to pick a gift if more than one idea
matches the name. Events and names can be resolved one at a time. Plan shared
or multi-recipient gifts in the event itself.

## Events, groups, and interests

Both chat and the Mac connector use the same signed, ten-minute preview,
explicit confirmation, receipt, and signed-in web Undo. Preview never writes.
Confirmation checks the verified viewer and current state under lock. Retrying
one request ID replays its receipt; changing its body conflicts.

- “Add event Secret Santa on December 20” works without selecting an event.
  A date without a year means its next occurrence, including today. The card
  shows the full date. ISO dates such as `2027-12-20` also work. The connector's
  `create_event` takes `name`, `date`, and optional `occasion_type` (`holiday`,
  `recurring`, or `other`, the default). A same-name, same-date event is refused,
  ignoring name case. Its receipt offers **Switch to created event**.
- “Add Taylor to group Teachers” and “Put Taylor in Teachers” use `add_to_group`
  with `occurrence_id`, `person_id`, and `group_name`. Review says whether the
  event group is new. A new group uses the existing per-person shape; an exact
  case-insensitive name reuses the event group. A matching legacy/default group
  keeps its current visible members when the event group is created, as with
  import. Existing members are refused.
- “Taylor likes puzzles and tea” uses `add_interests` with `occurrence_id`,
  `person_id`, and 1–10 strings of up to 100 characters. Review shows exactly
  what will be appended: whitespace is trimmed and duplicates are matched
  without case. Existing entries are preserved. If
  `FAMILY_RECORD_INTERESTS_ENABLED=true`, this operation plainly directs the
  member to the person's profile, because that separate interests path cannot
  share this receipt transaction. This feature never changes the flag.

Choose a person or event when asked; a partial or ambiguous person name is
never silently selected. Closed events refuse group and interest changes.
Gift names containing “likes”, “group”, or “event” keep their gift meaning.

Undo removes a created event only while it is unchanged and has no dependents,
including envelopes or groups. Otherwise it returns a plain 409 without
identifying dependents. Group Undo removes this membership only while the
membership is unchanged; it removes the group only if this receipt created it,
it is now empty, and the group is unedited. Interest Undo restores the prior
list only while the person is unchanged. Undoing an interest addition also
preserves the earlier recipient action's Undo when its plan and profile are
otherwise unchanged. Gift concealment and viewer binding remain in force.
There is no connector Undo tool: use the signed-in web receipt.

## Instance assistant setting

Set `GIFTING_ASSISTANT` on the API instance; no database change is needed.

| Value | In-app chat | Paired connector | New pairing |
| --- | --- | --- | --- |
| `included` (default) | Available | Available | Available |
| `byo` | Plain refusal | Available | Available |
| `off` | Plain refusal | Plain refusal | Refused |

`included` preserves today's family behavior and is what a paid plan would
switch on. `byo` means a member uses their own agent subscription through the
Mac connector. Confetti stores no model-provider key and has no billing or
plan table. All three settings leave ordinary signed-in app actions, event
pages, roll call, and web Undo available. The setting changes assistant entry
points on the one reviewed interface, not identity or credential scope.

## Pair Confetti on your Mac

Use your own macOS login, Confetti account, and fresh agent chat. Your Confetti
account must already be linked to your household person. You can approve a Mac from the web dashboard with your existing password
or from the iPhone app after signing in with Apple. In the app, open
**More → Budget**, then **More → Connect a Mac** in the web navigation.

1. Run the API migrations on your private Confetti instance with
   `uv run alembic upgrade head` from `services/api`.
2. On the Mac, run `uv sync --extra mcp --locked` from `services/api`. Use
   the same HTTPS origin you open in the browser over your household network
   or VPN. For a registered DNS name, set `--approved-host` to the exact
   hostname, without the scheme or port. Replace the example hostname in all
   commands below. Private HTTPS IPs and hostnames under `.local` or
   `.home.arpa` work without that flag. HTTP is limited to loopback, such as a
   locally forwarded gateway.
3. From `services/api`, start pairing.

   ```sh
   .venv/bin/confetti-mcp --origin https://gateway.example.test \
     --approved-host gateway.example.test --profile personal pair
   ```

   Open the printed pairing page in the browser where you signed into
   Confetti at that origin. Check the address and account, enter the
   twelve-character code, then click **Approve pairing**. Back in the
   terminal, verify the account and type `yes` to store the pairing in macOS
   Keychain. The code expires after five minutes. The pairing lasts eight hours.

The connector checks DNS on every request and requires all results to be
RFC 1918 IPv4, IPv6 unique-local, link-local, or loopback addresses. It connects
directly to a checked address and validates TLS against the original hostname. It rejects
redirects and ignores environment proxy settings. For a certificate issued
by your own CA, add `--ca-file /absolute/path/household-ca.pem` to each connector
command and trust that CA in your browser.

## Use it with a paid subscription

The connector and macOS approval dialog run on your Mac. Your CLI sends chat
messages and relevant tool results to its model provider. Use the local
terminal client with a signed-in subscription and access to the household
gateway. Subscription sign-in is separate from Confetti pairing.

### Codex CLI

Run `codex login` and complete the ChatGPT browser sign-in yourself. Check that
`codex login status` reports ChatGPT authentication. Add this to your Codex
user config (`~/.codex/config.toml` by default), using the absolute path to the
installed connector and the same origin and profile you used for pairing.

```toml
[mcp_servers.confetti]
command = "/absolute/path/services/api/.venv/bin/confetti-mcp"
args = ["--origin", "https://gateway.example.test", "--approved-host", "gateway.example.test", "--profile", "personal", "serve"]
tool_timeout_sec = 120
```

Run `codex mcp list`, then start `codex` and check the server with `/mcp`.
[Codex MCP setup](https://developers.openai.com/codex/mcp)

### Claude Code

Run `claude auth login --claudeai` and complete the Claude subscription sign-in
yourself. If your terminal sets `ANTHROPIC_API_KEY`, unset it for this session
so Claude Code uses your subscription. Register the local server using the
same origin and profile you used for pairing.

```sh
claude mcp add --transport stdio --scope user confetti -- \
  /absolute/path/services/api/.venv/bin/confetti-mcp \
  --origin https://gateway.example.test --approved-host gateway.example.test \
  --profile personal serve
```

Run `claude mcp list`, then start `claude` and check the server with `/mcp`.
[Claude Code MCP setup](https://code.claude.com/docs/en/mcp)

### Read, confirm, and revoke

Ask “Who still needs gifts?” and select an event if asked. To write, review
the exact change in chat and press **Apply** in the macOS confirmation dialog.
The same paired account can inspect the receipt and use Undo in the Confetti
web app.

To revoke a pairing, run the same connector command with `logout` instead
of `pair`. It revokes that server credential and removes its Keychain entry.
If you switch accounts, start a fresh chat after pairing again.

The scoped credential works only for the paired account's profile, gifting
context, previews, confirmation, and receipt inspection.

## Verify with synthetic data

From `services/api`:

```sh
uv run --locked --extra dev --extra mcp python scripts/verify_local_gifting.py
uv run --locked --extra dev --extra mcp pytest -q tests/unit/test_confetti_mcp_cli.py
```

The verifier starts FastAPI on loopback with a temporary SQLite database and
signs in two synthetic accounts. Real MCP ClientSessions drive separate
stdio processes against that listener. The verifier substitutes Keychain
and the macOS dialog, and requires no model or household credentials.
The pytest suite also drives the installed CLI and checks private DNS and
TLS using a synthetic gateway on loopback.


## Synthetic verification

From `services/api`, run:

```sh
uv run --extra dev --extra mcp python scripts/verify_local_gifting.py
```

The verifier starts its own loopback server and temporary synthetic SQLite
database. Two real MCP stdio clients check scoped reads, approval denial,
confirmation and replay. The buyer client creates an event, adds a recipient,
adds that person to a group, appends interests and saves an idea. The signed-in
web API then undoes those receipts in reverse order, and database queries
verify the event, occasion, recipient, envelope, membership, group and idea
rows are gone. Only the native macOS approval dialog and Keychain are injected.
The integration suites in `test_gifting_intake.py` and
`test_gifting_intake_postgres.py` also cover conflicts and two-account races
against a disposable migrated PostgreSQL database; use
`TEST_GIFTING_ACTION_POSTGRES_URL` as described in the existing action tests.
