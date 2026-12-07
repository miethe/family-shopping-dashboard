---
title: Confetti chat and local agent pairing
---

# Confetti chat and local agent pairing

## On your phone

Open an event in Confetti from your household network. Sign in with your own
household account and open **Who needs gifts? → Tell Confetti**. Use the
keyboard microphone or type into the chat. For example:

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

## Pair a Mac running a local model

Use each person's own macOS login, Confetti account, and fresh agent chat.
The account must already be bound to its household person in Confetti.
Normal browser sign-in works for both password and Apple accounts.

1. Run the API migrations on your private Confetti instance with
   `uv run alembic upgrade head` from `services/api`.
2. On the Mac, from a checkout at `services/api`, run
   `uv sync --extra mcp --locked`. Use the same gateway origin you
   normally open in Confetti. Use a private HTTPS hostname under `.local`
   or `.home.arpa`, a private HTTPS IP, or HTTP on localhost. For a private
   CA, add `--ca-file /absolute/path/household-ca.pem` to the connector
   commands and host configuration. The certificate must match the origin.
   A LAN gateway that currently serves HTTP can be reached on a Mac through
   an existing authenticated loopback tunnel. Open the Confetti web app
   through that same loopback origin before approving.
3. In a terminal run:

   ```sh
   .venv/bin/python -m app.confetti_mcp \
     --origin https://confetti.home.arpa --profile personal pair
   ```

   Open the pairing page printed by the terminal in your signed-in Confetti
   browser. Check the account shown on the page, enter the twelve-character
   code, then click **Approve pairing**. Back in the terminal, verify the
   account and type `yes` to store the pairing in macOS Keychain. The code
   expires after five minutes. The pairing lasts eight hours.
4. Add the following server to the local Codex configuration. Supply absolute
   paths for your checkout. The config contains only local routing settings.

   ```toml
   [mcp_servers.confetti]
   command = "/absolute/path/services/api/.venv/bin/python"
   args = ["-m", "app.confetti_mcp", "--origin", "https://confetti.home.arpa", "--profile", "personal", "serve"]
   cwd = "/absolute/path/services/api"
   tool_timeout_sec = 120
   ```

5. Run Codex with a tool-capable local model available in Ollama.

   ```sh
   codex --oss --local-provider ollama -m YOUR_LOCAL_MODEL
   ```

   Verify the local model and the Confetti server in that session. Ask
   “Who still needs gifts?” Select an event if asked. To write, review the
   exact change in chat and press **Apply** in the macOS confirmation dialog.
   The receipt can be inspected by the same paired account. Use the signed-in
   Confetti app for Undo. Keep household conversations and model inference
   on your own machine.

To revoke a pairing, run the same connector command with `logout` instead
of `pair`. It revokes that server credential and removes its Keychain entry.
If you switch accounts, start a fresh chat after pairing again.

The iPhone uses the web chat over the household gateway. The stdio connector
and its approval dialog run on the Mac. No browser extension or public endpoint
is needed. The scoped credential works only for the current account profile,
gifting context, previews, confirmation, and receipt inspection.

## Verify with synthetic data

From `services/api`:

```sh
uv run --locked --extra dev --extra mcp python scripts/verify_local_gifting.py
```

The verifier starts FastAPI on loopback with a temporary SQLite database and
signs in two synthetic accounts. Real MCP ClientSessions drive separate
stdio processes against that listener. The verifier substitutes Keychain
and the macOS dialog, and requires no model or household credentials.
