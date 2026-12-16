"""Local Confetti MCP server. Credentials stay in macOS Keychain."""

import argparse
import asyncio
import ipaddress
import re
import secrets
import socket
import ssl
import sys
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from app.schemas.gifting_action import (
    ActionConfirmation,
    ActionPreview,
    DatabaseId,
    GiftingOperation,
)
from app.services.gifting_agent import PREFIX as CREDENTIAL_PREFIX
from app.services.gifting_agent import credential_digest

PREFIX = "/api/v1"
# Static, viewer-safe refusals from the reviewed interface. Other backend text
# remains concealed behind the existing generic status messages.
PLAIN_REFUSALS = {
    "An event with that name and date already exists.",
    "This recipient is already in that group.",
    "Those interests are already recorded.",
    "Add interests in the person's profile while family-record interests are enabled.",
    "The gifting assistant is off on this instance.",
    "The gifting assistant is off; new pairing is disabled.",
}
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
REVIEWED_WRITE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
APPROVAL_SCRIPT = """
on run argv
    display dialog (item 1 of argv) with title "Approve Confetti change" ¬
        buttons {"Cancel", "Apply"} default button "Cancel" cancel button "Cancel" ¬
        giving up after 90
    return button returned of result
end run
"""


IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)
DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DNS_NAME = re.compile(rf"(?:{DNS_LABEL}\.)+{DNS_LABEL}")


def private_address(address: IPAddress, *, loopback_only: bool) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback or (
        not loopback_only
        and (address.is_link_local or any(address in network for network in PRIVATE_NETWORKS))
    )


def private_origin(value: str, approved_host: str | None = None) -> str:
    try:
        url = httpx.URL(value)
        if "@" in value or "#" in value or url.raw_path != b"/" or not url.host or url.port == 0:
            raise ValueError
        host = url.raw_host.decode("ascii").removesuffix(".").lower()
        if approved_host is not None and approved_host.lower().removesuffix(".") != host:
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None:
            allowed = url.scheme in ("https", "http") and private_address(
                address, loopback_only=url.scheme == "http"
            )
        else:
            allowed = (host == "localhost" and url.scheme in ("http", "https")) or (
                url.scheme == "https"
                and DNS_NAME.fullmatch(host)
                and (host.endswith((".local", ".home.arpa")) or approved_host is not None)
            )
        if not allowed:
            raise ValueError
        return str(url).rstrip("/")
    except (ValueError, httpx.InvalidURL):
        raise argparse.ArgumentTypeError(
            "Use private HTTPS or loopback HTTP. For other DNS names, pass the exact "
            "private gateway hostname as --approved-host."
        ) from None


async def checked_addresses(origin: httpx.URL) -> list[str]:
    host = origin.raw_host.decode("ascii")
    loopback_only = origin.scheme == "http" or host.removesuffix(".") == "localhost"
    port = origin.port or (443 if origin.scheme == "https" else 80)
    try:
        # Resolve once per request. The client will dial these numeric addresses directly.
        results = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(
                host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
            ),
            timeout=15,
        )
    except (OSError, TimeoutError):
        raise RuntimeError("Confetti's private gateway could not be resolved") from None
    addresses = list(
        dict.fromkeys(
            f"{sockaddr[0]}%{sockaddr[3]}"
            if family == socket.AF_INET6 and sockaddr[3]
            else sockaddr[0]
            for family, _, _, _, sockaddr in results
        )
    )
    if not addresses or any(
        not private_address(ipaddress.ip_address(address), loopback_only=loopback_only)
        for address in addresses
    ):
        raise RuntimeError(
            "Confetti's gateway must resolve exclusively to allowed private addresses"
        ) from None
    return addresses


def credential_store():
    from keyring.backends.macOS import Keyring

    return Keyring()


class NotPairedError(RuntimeError):
    """The household account has not approved this connector credential."""


class ConfettiAPI:
    def __init__(
        self,
        origin: str,
        profile: str,
        ca_file: Path | None = None,
        *,
        approved_host: str | None = None,
    ):
        self.origin = private_origin(origin, approved_host)
        self.url = httpx.URL(self.origin)
        self.profile = profile
        self.tls = ssl.create_default_context(cafile=ca_file)
        self.service = f"Confetti MCP {self.origin}"

    def credential(self):
        try:
            token = credential_store().get_password(self.service, self.profile)
        except Exception:
            raise RuntimeError("The macOS Keychain is unavailable") from None
        if token is None:
            raise RuntimeError("Pair this Confetti profile in a local terminal")
        return token

    async def request(self, method, path, *, data=None, params=None, token=None, authenticate=True):
        addresses = await checked_addresses(self.url)
        if authenticate and token is None:
            token = self.credential()
        headers = {"Host": self.url.netloc.decode("ascii")}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        extensions = {"sni_hostname": self.url.raw_host.decode("ascii").removesuffix(".")}
        try:
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=15, verify=self.tls
            ) as client:
                for address in addresses:
                    url = self.url.copy_with(host=address, path=PREFIX + path)
                    try:
                        response = await client.request(
                            method,
                            url,
                            headers=headers,
                            json=data,
                            params=params,
                            extensions=extensions,
                        )
                    except (httpx.ConnectError, httpx.ConnectTimeout):
                        # Only retry before a request can reach the gateway.
                        continue
                    break
                else:
                    raise httpx.ConnectError("No private gateway address reachable")
        except httpx.HTTPError:
            raise RuntimeError("Confetti could not be reached on its private connection") from None
        if response.status_code == 401:
            raise NotPairedError("Approve this pairing from your signed-in Confetti account.")
        if response.status_code >= 300:
            if response.status_code in {403, 409}:
                try:
                    message = response.json().get("error", {}).get("message")
                except (ValueError, AttributeError):
                    message = None
                if isinstance(message, str) and message in PLAIN_REFUSALS:
                    raise RuntimeError(message)
            messages = {
                403: "This account cannot access that Confetti operation.",
                404: "Confetti could not find that record in this account's view.",
                409: "The Confetti change conflicted with current data. Review the event again.",
                422: "Confetti rejected the action values.",
            }
            raise RuntimeError(messages.get(response.status_code, "Confetti rejected the request."))
        return response.json() if response.content else {}


async def mac_approval(review: str) -> bool:
    try:
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/osascript",
            "-e",
            APPROVAL_SCRIPT,
            review,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        raise RuntimeError("The local macOS approval dialog could not open") from None
    try:
        output, _ = await process.communicate()
        return process.returncode == 0 and output.strip() == b"Apply"
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


def preview_details(preview):
    # The draft handle is safe to put in chat. Keep the HMAC on the adapter.
    return preview.model_dump(mode="json", exclude={"preview_token"})


def approval_text(preview: ActionPreview, email: str) -> str:
    action = preview.action.model_dump(mode="json")
    operation = action.pop("type").replace("_", " ")
    event_id = action.pop("occurrence_id", None)
    person_id = action.pop("person_id", None)
    recipient_id = f" (#{person_id})" if person_id is not None else ""
    coverage = preview.coverage
    if preview.action.type == "add_interests":
        action.pop("interests", None)
    lines = [
        f"Account: {email}",
        f"Event: {preview.occurrence_name} ({preview.occurrence_date}"
        + (f", #{event_id})" if event_id is not None else ", new event)"),
        f"Recipient: {preview.recipient_name}{recipient_id}",
        f"Change: {operation}",
        ", ".join(f"{key.replace('_', ' ')}: {value}" for key, value in action.items()),
    ]
    if preview.action.type == "add_to_group":
        lines.append(
            "Group: " + ("create new group" if preview.group_is_new else "add to existing group")
        )
    if preview.action.type == "add_interests":
        lines.append("Interests to append: " + ", ".join(preview.interests_added or []))
    if preview.gift_name is not None:
        lines.append(f"Gift: {preview.gift_name} · quantity {preview.gift_quantity}")
        if action.get("unit_price") is None:
            lines.append(f"Existing unit price: {preview.unit_price_before}")
    if preview.action.type == "set_budget":
        lines.append(f"Previous budget: {preview.budget_before}")
    elif coverage.target is not None:
        lines.append(f"Remaining gifts: {coverage.remaining_before} → {coverage.remaining_after}")
    # User-supplied fields stay on their own lines. Escape formatting controls,
    # including bidi overrides, while preserving ordinary names in any script.
    return "\n".join(
        "".join(
            f"\\u{ord(char):04x}" if unicodedata.category(char) in {"Cc", "Cf"} else char
            for char in line
        )
        for line in lines
    )


@dataclass
class Draft:
    preview: ActionPreview
    viewer: int
    approved: bool = False


def create_server(api, approve=mac_approval):
    server = FastMCP(
        "Confetti",
        instructions=(
            "Use current-viewer context to resolve event, recipient, and idea IDs. "
            "Ask the user about any ambiguity, including how many gifts to plan. "
            "Show the exact preview and ask whether to proceed before calling confirm. "
            "Confirm also opens a local approval dialog. Never ask for credentials in chat."
        ),
        log_level="CRITICAL",
    )
    drafts: OrderedDict[UUID, Draft] = OrderedDict()
    confirmation_lock = asyncio.Lock()
    viewer_id = None

    async def viewer():
        nonlocal viewer_id
        token = api.credential()
        profile = await api.request("GET", "/auth/me", token=token)
        if viewer_id is not None and viewer_id != profile["id"]:
            drafts.clear()
            raise RuntimeError("The paired account changed. Restart Confetti in a fresh chat.")
        viewer_id = profile["id"]
        return profile, token

    @server.tool(annotations=READ_ONLY, structured_output=True)
    async def gifting_context(occurrence_id: DatabaseId | None = None) -> dict[str, Any]:
        """List events, or read the selected event's visible recipients, gaps, and gifts."""
        _, token = await viewer()
        params = {} if occurrence_id is None else {"occurrence_id": occurrence_id}
        return await api.request("GET", "/gifting/chat/context", params=params, token=token)

    @server.tool(annotations=READ_ONLY, structured_output=True)
    async def gifting_preview(action: GiftingOperation) -> dict[str, Any]:
        """Review one exact event, group, interests, gift, budget, or recipient change.

        A target must be explicit.
        """
        profile, token = await viewer()
        request_id = uuid4()
        data = await api.request(
            "POST",
            "/gifting/actions/preview",
            token=token,
            data={
                "request_id": str(request_id),
                "action": action.model_dump(mode="json"),
            },
        )
        preview = ActionPreview.model_validate(data)
        drafts[request_id] = Draft(preview, profile["id"])
        if len(drafts) > 32:
            drafts.popitem(last=False)
        return preview_details(preview)

    @server.tool(annotations=REVIEWED_WRITE, structured_output=True)
    async def gifting_confirm(request_id: UUID) -> dict[str, Any]:
        """Confirm a reviewed draft with the household member's local approval."""
        async with confirmation_lock:
            profile, token = await viewer()
            draft = drafts.get(request_id)
            if draft is None or draft.viewer != profile["id"]:
                raise RuntimeError("Preview this change again in the current chat")
            preview = draft.preview
            if not draft.approved:
                if preview.expires_at <= datetime.now(UTC):
                    raise RuntimeError("This preview expired. Preview it again.")
                if not await approve(approval_text(preview, profile["email"])):
                    return {"status": "cancelled"}
                draft.approved = True
                _, token = await viewer()
            confirmation = ActionConfirmation(
                request_id=request_id,
                action=preview.action,
                preview_token=preview.preview_token,
            )
            return await api.request(
                "POST",
                "/gifting/actions/confirm",
                token=token,
                data=confirmation.model_dump(mode="json"),
            )

    @server.tool(annotations=READ_ONLY, structured_output=True)
    async def gifting_receipt(receipt_id: UUID) -> dict[str, Any]:
        """Read a receipt in the signed-in account. Use Confetti's in-app Undo to reverse it."""
        _, token = await viewer()
        return await api.request("GET", f"/gifting/actions/receipts/{receipt_id}", token=token)

    return server


async def pair(api):
    if not sys.stdin.isatty():
        raise RuntimeError("Pair from an interactive terminal")
    try:
        store = credential_store()
        already_paired = store.get_password(api.service, api.profile) is not None
    except Exception:
        raise RuntimeError("The macOS Keychain is unavailable") from None
    if already_paired:
        raise RuntimeError("Run logout before pairing this profile again")
    token = CREDENTIAL_PREFIX + secrets.token_urlsafe(32)
    challenge = await api.request(
        "POST",
        "/gifting/chat/pair/start",
        authenticate=False,
        data={"credential_digest": credential_digest(token)},
    )
    expires = datetime.fromisoformat(challenge["expires_at"])
    print(
        f"Open {api.origin}/connect in Confetti. On iPhone you can use Connect a Mac. "
        f"Enter {challenge['code']} there and approve. This terminal will wait for approval.",
        flush=True,
    )
    while datetime.now(UTC) < expires:
        try:
            profile = await api.request("GET", "/auth/me", token=token)
        except NotPairedError:
            await asyncio.sleep(2)
            continue
        print(f"Approved as {profile['email']}.")
        if input("Keep this pairing in your macOS Keychain? Type yes to keep it: ") != "yes":
            await api.request("POST", "/gifting/chat/pair/revoke", token=token)
            raise RuntimeError("Pairing discarded.")
        try:
            store.set_password(api.service, api.profile, token)
        except Exception:
            await api.request("POST", "/gifting/chat/pair/revoke", token=token)
            raise RuntimeError("The macOS Keychain could not save this pairing") from None
        print(f"Paired Confetti profile {api.profile}.")
        return
    raise RuntimeError("The pairing code expired. Start a new pairing.")


async def logout(api):
    try:
        store = credential_store()
        token = store.get_password(api.service, api.profile)
    except Exception:
        raise RuntimeError("The macOS Keychain is unavailable") from None
    if token is not None:
        await api.request("POST", "/gifting/chat/pair/revoke", token=token)
        try:
            store.delete_password(api.service, api.profile)
        except Exception:
            raise RuntimeError(
                "Pairing revoked. The Keychain entry could not be removed."
            ) from None
    print("Confetti pairing revoked and removed from this Mac.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--approved-host", help="Exact private HTTPS gateway DNS name to allow")
    parser.add_argument("--profile", default="default", help="Local Keychain profile name")
    parser.add_argument(
        "--ca-file", type=Path, help="PEM CA for a privately issued LAN certificate"
    )
    parser.add_argument("command", choices=("pair", "logout", "serve"))
    args = parser.parse_args()
    try:
        api = ConfettiAPI(args.origin, args.profile, args.ca_file, approved_host=args.approved_host)
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    except OSError:
        parser.exit(1, "Could not load the configured TLS CA.\n")
    try:
        if args.command == "serve":
            create_server(api).run(transport="stdio")
        elif args.command == "pair":
            asyncio.run(pair(api))
        else:
            asyncio.run(logout(api))
    except RuntimeError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
