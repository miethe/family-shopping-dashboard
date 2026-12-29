"""Every route, assistant tool and live-event sender needs a recorded privacy decision.

A gift for someone must stay hidden from that person. When one of these tests fails, a new
surface was added (or an old one changed how it reads). Decide how it hides a gift from its
recipient, prove it in tests/integration/test_recipient_privacy_surfaces.py or
test_recipient_visibility.py, and then list it here. Do not list it first.
"""

import ast
from pathlib import Path

from fastapi.routing import APIRoute, APIWebSocketRoute

import app as app_package
from app.core.deps import AGENT_ROUTES, get_gift_db
from app.main import app

V1 = "/api/v1"
APP_DIR = Path(app_package.__file__).parent


def table(text):
    return {tuple(line.split()) for line in text.strip().splitlines()}


# These read through get_gift_db, which applies the viewer to every ORM gift read.
VIEWER_SCOPED = table("""
GET /api/v1/activity
GET /api/v1/activity/entity/{entity_type}/{entity_id}
GET /api/v1/activity/user/{user_id}
GET /api/v1/brands
POST /api/v1/brands
GET /api/v1/brands/guess
GET /api/v1/brands/recents
POST /api/v1/budgets/occasions/{occasion_id}
GET /api/v1/budgets/occasions/{occasion_id}/entities
POST /api/v1/budgets/occasions/{occasion_id}/entities
GET /api/v1/budgets/occasions/{occasion_id}/entities/{entity_type}/{entity_id}
DELETE /api/v1/budgets/occasions/{occasion_id}/entities/{entity_type}/{entity_id}
GET /api/v1/budgets/occasions/{occasion_id}/meter
GET /api/v1/budgets/occasions/{occasion_id}/warning
GET /api/v1/comments
POST /api/v1/comments
PATCH /api/v1/comments/{comment_id}
DELETE /api/v1/comments/{comment_id}
GET /api/v1/dashboard
POST /api/v1/gifting/actions/confirm
POST /api/v1/gifting/actions/preview
GET /api/v1/gifting/actions/receipts/{receipt_id}
POST /api/v1/gifting/actions/receipts/{receipt_id}/undo
GET /api/v1/gifting/budgets
GET /api/v1/gifting/chat/context
POST /api/v1/gifting/chat/message
POST /api/v1/gifting/envelopes/{identifier}/gifts
PATCH /api/v1/gifting/gifts/{identifier}
POST /api/v1/gifting/ideas
GET /api/v1/gifting/ideas
POST /api/v1/gifting/import/confirm
POST /api/v1/gifting/import/preview
GET /api/v1/gifting/import/receipts/{receipt_id}
GET /api/v1/gifting/occurrences
POST /api/v1/gifting/occurrences
GET /api/v1/gifting/occurrences/{identifier}
PATCH /api/v1/gifting/occurrences/{identifier}
GET /api/v1/gifting/occurrences/{identifier}/budgets
GET /api/v1/gifting/occurrences/{identifier}/closet
GET /api/v1/gifting/occurrences/{identifier}/groups
POST /api/v1/gifting/occurrences/{identifier}/groups
PUT /api/v1/gifting/occurrences/{identifier}/people/{person_id}
GET /api/v1/gifting/occurrences/{identifier}/roll-call
POST /api/v1/gifting/occurrences/{identifier}/roll-call/matches
POST /api/v1/gifting/occurrences/{identifier}/roll-call/matches/{placement_id}/undo
POST /api/v1/gifting/occurrences/{identifier}/roll-call/plan-everyone
GET /api/v1/gifting/people/{identifier}
GET /api/v1/gifts
POST /api/v1/gifts
PATCH /api/v1/gifts/bulk
GET /api/v1/gifts/legacy-reveal-candidates
POST /api/v1/gifts/legacy-reveal-candidates/{gift_id}/{person_id}
GET /api/v1/gifts/linked-to-person/{person_id}
GET /api/v1/gifts/lookup
POST /api/v1/gifts/lookup
POST /api/v1/gifts/preview
GET /api/v1/gifts/search
PATCH /api/v1/gifts/{gift_id:int}
GET /api/v1/gifts/{gift_id}
DELETE /api/v1/gifts/{gift_id}
POST /api/v1/gifts/{gift_id}/lookup
POST /api/v1/gifts/{gift_id}/mark-purchased
GET /api/v1/gifts/{gift_id}/people
POST /api/v1/gifts/{gift_id}/people
DELETE /api/v1/gifts/{gift_id}/people/{person_id}
POST /api/v1/gifts/{gift_id}/reveal/{person_id}
GET /api/v1/ideas/inbox
PUT /api/v1/list-items/{item_id}/assign
PUT /api/v1/list-items/{item_id}/status
GET /api/v1/lists
POST /api/v1/lists
GET /api/v1/lists/{list_id}
PUT /api/v1/lists/{list_id}
DELETE /api/v1/lists/{list_id}
GET /api/v1/lists/{list_id}/items
POST /api/v1/lists/{list_id}/items
GET /api/v1/occasions
POST /api/v1/occasions
POST /api/v1/occasions/seed-holidays
GET /api/v1/occasions/upcoming
GET /api/v1/occasions/{occasion_id:int}
PUT /api/v1/occasions/{occasion_id}
DELETE /api/v1/occasions/{occasion_id}
GET /api/v1/occasions/{occasion_id}/persons
POST /api/v1/occasions/{occasion_id}/persons
PUT /api/v1/occasions/{occasion_id}/persons
DELETE /api/v1/occasions/{occasion_id}/persons
GET /api/v1/persons
POST /api/v1/persons
GET /api/v1/persons/{person_id}
PUT /api/v1/persons/{person_id}
DELETE /api/v1/persons/{person_id}
GET /api/v1/persons/{person_id}/budgets
GET /api/v1/persons/{person_id}/occasions/{occasion_id}/budget
PUT /api/v1/persons/{person_id}/occasions/{occasion_id}/budget
GET /api/v1/stores
POST /api/v1/stores
GET /api/v1/stores/recents
GET /api/v1/stores/search
GET /api/v1/stores/{store_id}
PATCH /api/v1/stores/{store_id}
DELETE /api/v1/stores/{store_id}
GET /uploads/{filename}
HEAD /uploads/{filename}
""")

# These do not apply a viewer, so they must never read or report a gift. The websocket sends
# nothing by itself: ConnectionManager.broadcast_event asks per viewer before every send.
NO_GIFT_DATA = {
    "service banner and health": table("""
GET /
GET /health
"""),
    "accounts and sign-in": table("""
POST /api/v1/auth/apple
POST /api/v1/auth/apple/challenge
GET /api/v1/auth/apple/link
POST /api/v1/auth/apple/link
DELETE /api/v1/auth/apple/link
POST /api/v1/auth/login
GET /api/v1/auth/me
POST /api/v1/auth/refresh
POST /api/v1/auth/register
GET /api/v1/auth/registration
POST /api/v1/auth/session/refresh
POST /api/v1/auth/session/revoke
POST /api/v1/auth/sessions/revoke-all
GET /api/v1/users/me
GET /api/v1/users/{user_id}
PUT /api/v1/users/{user_id}
DELETE /api/v1/users/{user_id}
"""),
    "assistant pairing handshake": table("""
GET /api/v1/gifting/chat/pair
GET /api/v1/gifting/chat/pair/page.js
POST /api/v1/gifting/chat/pair/approve
POST /api/v1/gifting/chat/pair/revoke
POST /api/v1/gifting/chat/pair/start
"""),
    "who is who, and the owner's preview token": table("""
GET /api/v1/person-bindings
POST /api/v1/person-bindings/{person_id}
DELETE /api/v1/person-bindings/{person_id}
POST /api/v1/person-bindings/{person_id}/preview
"""),
    "form options, household groups and holidays": table("""
GET /api/v1/field-options
POST /api/v1/field-options
GET /api/v1/field-options/{option_id}
PUT /api/v1/field-options/{option_id}
DELETE /api/v1/field-options/{option_id}
GET /api/v1/groups
POST /api/v1/groups
GET /api/v1/groups/{group_id}
PUT /api/v1/groups/{group_id}
DELETE /api/v1/groups/{group_id}
GET /api/v1/holidays
POST /api/v1/holidays
GET /api/v1/holidays/active-theme
PUT /api/v1/holidays/{holiday_id}
"""),
    "stores the caller's own upload; brand marks by content hash": table("""
POST /api/v1/upload/image
GET /api/v1/upload/image/config
GET /api/v1/catalog-marks/{ref}
HEAD /api/v1/catalog-marks/{ref}
"""),
    "live events, gated per viewer when sent": {("WS", "/ws")},
}

FRAMEWORK_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}

# Each MCP tool and the backend routes it calls. The backend applies the paired viewer.
MCP_TOOLS = {
    "gifting_context": {("GET", "/gifting/chat/context")},
    "gifting_preview": {("POST", "/gifting/actions/preview")},
    "gifting_confirm": {("POST", "/gifting/actions/confirm")},
    "gifting_receipt": {("GET", "/gifting/actions/receipts/{receipt_id}")},
}


def reads_as_viewer(dependant):
    return dependant.call is get_gift_db or any(map(reads_as_viewer, dependant.dependencies))


def registered():
    scoped, unscoped, other = set(), set(), set()
    for route in app.routes:
        if isinstance(route, APIRoute):
            keys = {(method, route.path) for method in route.methods}
        elif isinstance(route, APIWebSocketRoute):
            keys = {("WS", route.path)}
        else:
            other.add(getattr(route, "path", repr(route)))
            continue
        (scoped if reads_as_viewer(route.dependant) else unscoped).update(keys)
    return scoped, unscoped, other


def test_every_route_has_a_privacy_decision():
    scoped, unscoped, other = registered()
    no_gift_data = set().union(*NO_GIFT_DATA.values())
    listed = VIEWER_SCOPED | no_gift_data
    assert (scoped | unscoped) - listed == set(), "New route without a privacy decision"
    assert listed - (scoped | unscoped) == set(), "Listed route no longer exists"
    assert VIEWER_SCOPED - scoped == set(), "Gift route stopped reading as the viewer"
    assert no_gift_data - unscoped == set(), "Route now reads gifts; move its decision"
    # A mounted app or static folder would serve bytes without any viewer.
    assert other == FRAMEWORK_PATHS


def test_no_route_is_listed_twice():
    groups = [VIEWER_SCOPED, *NO_GIFT_DATA.values()]
    assert sum(map(len, groups)) == len(set().union(*groups))


def request_path(node):
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) else f"{{{ast.unparse(part.value)}}}"
            for part in node.values
        )
    return ast.literal_eval(node)


def test_every_mcp_tool_has_a_privacy_decision():
    # Read the source, so this also runs where the optional mcp extra is not installed.
    tree = ast.parse((APP_DIR / "confetti_mcp.py").read_text())
    server_uses = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "server"
    }
    assert server_uses == {"tool"}, "Resources, prompts and added tools need a decision too"
    tools = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef) and any(
            ast.unparse(decorator).startswith("server.tool") for decorator in node.decorator_list
        ):
            tools[node.name] = {
                (ast.literal_eval(call.args[0]), request_path(call.args[1]))
                for call in ast.walk(node)
                if isinstance(call, ast.Call) and ast.unparse(call.func) == "api.request"
            }
    assert tools == MCP_TOOLS


def test_the_agent_credential_reaches_only_the_decided_tool_routes():
    called = set().union(*MCP_TOOLS.values())
    assert AGENT_ROUTES == {(method, V1 + path) for method, path in called} | {
        ("GET", f"{V1}/auth/me")
    }
    assert {(method, V1 + path) for method, path in called} <= VIEWER_SCOPED


def test_every_live_event_sender_has_a_privacy_decision():
    senders = {"broadcast_event": set(), "send_json": set(), "send_text": set()}
    for path in APP_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in senders:
                    senders[node.func.attr].add(path.relative_to(APP_DIR).as_posix())
    assert senders == {
        # Every call passes can_view, which checks the gift for each connected viewer.
        "broadcast_event": {"services/list_item.py"},
        # The socket endpoint only acknowledges; the manager sends after can_view.
        "send_json": {"api/ws.py", "services/ws_manager.py"},
        "send_text": set(),
    }
