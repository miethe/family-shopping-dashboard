"""Instance configuration for assistant entry points on the reviewed interface."""

from fastapi import Request

from app.core.config import settings
from app.core.exceptions import ForbiddenError
from app.services.gifting_agent import PREFIX


def require_connector(request: Request):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if (
        settings.GIFTING_ASSISTANT == "off"
        and scheme.lower() == "bearer"
        and token.startswith(PREFIX)
    ):
        raise ForbiddenError(message="The gifting assistant is off on this instance.")


def require_chat():
    if settings.GIFTING_ASSISTANT != "included":
        raise ForbiddenError(
            message=(
                "In-app chat is disabled. Use your paired connector "
                "with your own agent subscription."
                if settings.GIFTING_ASSISTANT == "byo"
                else "The gifting assistant is off on this instance."
            )
        )
