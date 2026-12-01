"""Keep credentials out of server/HTTP transport logs, including legacy WS URLs."""

import logging
import re


class CredentialFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # ASGI trace dumps include entire scopes (headers) and message bodies.
        # SQL DEBUG emits result rows even when bind parameters are hidden.
        if record.name == "uvicorn.asgi" or (
            record.name.startswith(("sqlalchemy.engine", "aiosqlite", "psycopg"))
            and record.levelno < logging.INFO
        ):
            return False
        if (
            record.name == "uvicorn.access"
            and isinstance(record.args, tuple)
            and len(record.args) == 5
        ):
            # Uvicorn's AccessFormatter unpacks these five arguments itself.
            # Keep that contract instead of flattening the formatted message.
            client, method, path, version, code = record.args
            record.args = (client, method, str(path).split("?", 1)[0], version, code)
            return True
        message = record.getMessage()
        message = re.sub(r"\?[^\s\"'<>]*", "?[redacted]", message)
        message = re.sub(r"(?i)\bBearer\s+[^\s\"',}]+", "Bearer [redacted]", message)
        message = re.sub(r"(?i)(authorization\s*:\s*)[^\r\n]+", r"\1[redacted]", message)
        record.msg = message
        record.args = ()
        return True


def configure_credential_logging() -> None:
    # Logger filters run before handlers, including handlers installed by Uvicorn.
    for name in (
        "uvicorn.access",
        "uvicorn.error",
        "uvicorn.asgi",
        "httpx",
        "httpcore.http11",
        "httpcore.http2",
        "sqlalchemy.engine.Engine",
        "aiosqlite",
        "psycopg",
    ):
        logger = logging.getLogger(name)
        if not any(isinstance(f, CredentialFilter) for f in logger.filters):
            logger.addFilter(CredentialFilter())
