"""WebSocket connection manager for real-time updates."""

from collections.abc import Awaitable, Callable

from fastapi import WebSocket

from app.services.auth import AuthService

Viewer = tuple[int, int | None]


class ConnectionManager:
    """
    Manages WebSocket connections with topic-based subscriptions.

    Supports pub/sub pattern where clients subscribe to topics like:
    - "list:123" - Updates for a specific list
    - "occasion:456" - Updates for a specific occasion
    - "list-items:all" - All list item updates

    Example:
        manager = ConnectionManager()
        await manager.connect(websocket, "list:123")
        await manager.broadcast_to_topic("list:123", event)
        manager.disconnect(websocket, "list:123")
    """

    def __init__(self):
        # topic -> set of websocket connections
        self.connections: dict[str, set[WebSocket]] = {}
        # websocket -> set of topics (for cleanup on disconnect)
        self.subscriptions: dict[WebSocket, set[str]] = {}

        self.tokens: dict[WebSocket, str] = {}

    async def connect(self, websocket: WebSocket, topic: str) -> None:
        """Accept connection and subscribe to topic."""
        await websocket.accept()
        self.subscribe(websocket, topic)

    def subscribe(self, websocket: WebSocket, topic: str) -> None:
        """Subscribe a websocket to a topic."""
        if topic not in self.connections:
            self.connections[topic] = set()
        self.connections[topic].add(websocket)

        if websocket not in self.subscriptions:
            self.subscriptions[websocket] = set()
        self.subscriptions[websocket].add(topic)

    def unsubscribe(self, websocket: WebSocket, topic: str) -> None:
        """Unsubscribe a websocket from a topic."""
        if topic in self.connections:
            self.connections[topic].discard(websocket)
            if not self.connections[topic]:
                del self.connections[topic]

        if websocket in self.subscriptions:
            self.subscriptions[websocket].discard(topic)

    def authenticate(self, websocket: WebSocket, token: str) -> None:
        self.tokens[websocket] = token

    def viewers(self, topic: str) -> set[Viewer]:
        return {
            user_id for websocket in self.connections.get(topic, ())
            if (user_id := self._viewer(websocket)) is not None
        }

    def _viewer(self, websocket: WebSocket) -> Viewer | None:
        token = self.tokens.get(websocket)
        if token is None:
            return None
        auth = AuthService()
        person_id = auth.decode_viewer_token(token)
        if person_id is not None:
            return 0, person_id
        user_id = auth.decode_token(token)
        return (user_id, None) if user_id is not None else None

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove websocket from all topics."""
        self.tokens.pop(websocket, None)
        if websocket in self.subscriptions:
            topics = list(self.subscriptions[websocket])
            for topic in topics:
                self.unsubscribe(websocket, topic)
            del self.subscriptions[websocket]

    async def broadcast_event(
        self, event, can_view: Callable[[Viewer], Awaitable[bool]]
    ) -> None:
        """Send a gift-bearing event only to viewers authorized for that gift."""
        message = event.model_dump(mode="json")
        for websocket in tuple(self.connections.get(event.topic, ())):
            viewer = self._viewer(websocket)
            if viewer is None or not await can_view(viewer):
                continue
            if websocket not in self.connections.get(event.topic, ()):
                continue
            try:
                await websocket.send_json(message)
            except Exception:
                self.disconnect(websocket)


manager = ConnectionManager()
