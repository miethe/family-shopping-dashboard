"""Exercise the installed MCP command against a synthetic private HTTPS gateway."""

import json
import socket
import ssl
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

HOST = "gateway.example.test"
CLI = Path(sys.executable).with_name("confetti-mcp")
VIEWERS = {"first": 1, "second": 2}

# Only replace DNS and the Keychain in the child. The executable, stdio protocol,
# TLS verification, and network requests use their normal implementations.
STARTUP = """
import json
import os
import socket
from pathlib import Path

from app import confetti_mcp

resolve = socket.getaddrinfo

def synthetic_dns(host, port, *args, **kwargs):
    if host in ("gateway.example.test", "wrong.example.test"):
        dns_file = Path(os.environ["CONFETTI_TEST_DNS"])
        with dns_file.with_suffix(".lookups").open("a") as log:
            log.write(host + "\\n")
        addresses = json.loads(dns_file.read_text())
        return [row for address in addresses
                for row in resolve(address, port, *args, **kwargs)]
    return resolve(host, port, *args, **kwargs)

class SyntheticKeychain:
    def get_password(self, service, profile):
        assert service.startswith("Confetti MCP https://")
        return "synthetic-" + profile

socket.getaddrinfo = synthetic_dns
confetti_mcp.credential_store = SyntheticKeychain
"""


@pytest.fixture
def gateway(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    ca_file = tmp_path / "certificate.pem"
    ca_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file = tmp_path / "key.pem"
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(ca_file, key_file)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers["Host"]))
            profile = self.headers["Authorization"].removeprefix("Bearer synthetic-")
            if self.path == "/api/v1/auth/me":
                payload = {"id": VIEWERS[profile], "email": f"{profile}@example.test"}
            elif self.path.endswith("?occurrence_id=9"):
                self.send_response(302)
                self.send_header("Location", "/redirected")
                self.end_headers()
                return
            else:
                payload = {"viewer": VIEWERS[profile]}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, ca_file, requests
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.asyncio
async def test_installed_cli_private_https_profiles_and_dns_changes(gateway, tmp_path):
    mcp = pytest.importorskip("mcp")
    stdio_client = pytest.importorskip("mcp.client.stdio").stdio_client
    port, ca_file, requests = gateway
    (tmp_path / "sitecustomize.py").write_text(STARTUP)
    dns = tmp_path / "dns.json"

    async def verify(host, profile, *, check_changes=False, trusted=True):
        dns.write_text('["127.0.0.1"]')
        args = [
            "--origin",
            f"https://{host}:{port}",
            "--approved-host",
            host,
            "--profile",
            profile,
            "serve",
        ]
        if trusted:
            args += ["--ca-file", str(ca_file)]
        params = mcp.StdioServerParameters(
            command=str(CLI),
            args=args,
            env={
                "PYTHONPATH": str(tmp_path),
                "CONFETTI_TEST_DNS": str(dns),
                "HTTPS_PROXY": "http://127.0.0.1:1",
            },
        )
        async with stdio_client(params) as (read, write), mcp.ClientSession(read, write) as client:
            await client.initialize()
            result = await client.call_tool("gifting_context")
            if host != HOST or not trusted:
                assert result.isError
                return
            assert not result.isError
            assert result.structuredContent == {"viewer": VIEWERS[profile]}
            if check_changes:
                result = await client.call_tool("gifting_context", {"occurrence_id": 9})
                assert result.isError
                for records in (["127.0.0.1", "192.0.2.1"], ["192.0.2.1"]):
                    dns.write_text(json.dumps(records))
                    result = await client.call_tool("gifting_context")
                    assert result.isError
                    assert "exclusively" in result.content[0].text

    await verify(HOST, "first", check_changes=True)
    await verify(HOST, "second")
    await verify("wrong.example.test", "first")
    await verify(HOST, "first", trusted=False)
    # Each attempted gateway request resolves the hostname once. The TLS
    # connection must use the numeric result instead of looking up the name again.
    assert dns.with_suffix(".lookups").read_text().splitlines() == [
        *([HOST] * 8),
        "wrong.example.test",
        HOST,
    ]
    assert requests == [
        ("/api/v1/auth/me", f"{HOST}:{port}"),
        ("/api/v1/gifting/chat/context", f"{HOST}:{port}"),
        ("/api/v1/auth/me", f"{HOST}:{port}"),
        ("/api/v1/gifting/chat/context?occurrence_id=9", f"{HOST}:{port}"),
        ("/api/v1/auth/me", f"{HOST}:{port}"),
        ("/api/v1/gifting/chat/context", f"{HOST}:{port}"),
    ]


@pytest.mark.parametrize(
    ("origin", "args"),
    [
        (f"https://{HOST}", []),
        (f"https://{HOST}", ["--approved-host", f"other.{HOST}"]),
        (f"http://{HOST}", ["--approved-host", HOST]),
        ("https://192.0.2.1", []),
        ("https://0.0.0.0", []),
        ("https://224.0.0.1", []),
    ],
)
def test_cli_rejects_disallowed_origins(origin, args):
    pytest.importorskip("mcp")
    result = subprocess.run(
        [str(CLI), "--origin", origin, *args, "serve"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 2
    assert "Use private HTTPS or loopback HTTP" in result.stderr
    assert not result.stdout


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["http://localhost", "https://gateway.home.arpa"])
async def test_lan_names_are_checked_too(origin, monkeypatch):
    import asyncio

    confetti = pytest.importorskip("app.confetti_mcp")
    resolve = AsyncMock(
        return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("192.0.2.1", 443)),
        ]
    )
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    api = confetti.ConfettiAPI(origin, "synthetic")
    with pytest.raises(RuntimeError, match="exclusively"):
        await api.request("GET", "/auth/me", authenticate=False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "An event with that name and date already exists.",
            "An event with that name and date already exists.",
        ),
        (
            "Add interests in the person's profile while family-record interests are enabled.",
            "Add interests in the person's profile while family-record interests are enabled.",
        ),
        (
            "Synthetic hidden gift and recipient details",
            "The Confetti change conflicted with current data. Review the event again.",
        ),
    ],
)
async def test_connector_preserves_only_static_viewer_safe_refusals(monkeypatch, message, expected):
    confetti_mcp = pytest.importorskip("app.confetti_mcp")
    httpx = confetti_mcp.httpx
    client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda request: httpx.Response(409, json={"error": {"message": message}})
    )
    monkeypatch.setattr(confetti_mcp, "checked_addresses", AsyncMock(return_value=["127.0.0.1"]))
    monkeypatch.setattr(
        confetti_mcp.httpx, "AsyncClient", lambda **kw: client(transport=transport, **kw)
    )
    api = confetti_mcp.ConfettiAPI("http://127.0.0.1:1234", "synthetic")
    with pytest.raises(RuntimeError) as error:
        await api.request("POST", "/gifting/actions/preview", authenticate=False)
    assert str(error.value) == expected
