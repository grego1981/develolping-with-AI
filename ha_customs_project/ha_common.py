"""
ha_common.py - shared settings + WebSocket client for Home Assistant maintenance scripts.

Settings are read from a .env file (next to this file, or in the current directory).
Precedence: command-line flag > real environment variable > .env > built-in default.

    HA_URL          http://homeassistant.local:8123     (required)
    HA_TOKEN        long-lived access token             (required)
    HA_VERIFY_SSL   true | false   (default true; false for a self-signed https cert)
    HA_OUTPUT_DIR   where plans/backups are written     (default ./output)
    HA_TIMEOUT      seconds to wait for a reply         (default 30)

Usage in a new script:

    from ha_common import HA, add_connection_args, load_settings

    parser = argparse.ArgumentParser()
    add_connection_args(parser)
    args = parser.parse_args()
    settings = load_settings(args)

    async with HA(settings) as ha:
        devices = await ha.call("config/device_registry/list")
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import ssl
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import websockets
    from dotenv import load_dotenv
except ImportError as err:  # pragma: no cover
    sys.exit(f"Missing dependency ({err.name}): pip install -r requirements.txt")

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


@dataclass
class Settings:
    url: str
    token: str
    verify_ssl: bool
    output_dir: Path
    timeout: float


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in _TRUE:
        return True
    if val in _FALSE:
        return False
    sys.exit(f"{name}={raw!r} is not a boolean (use true/false)")


def add_connection_args(parser: argparse.ArgumentParser) -> None:
    """Add the optional overrides every script shares."""
    g = parser.add_argument_group("connection (defaults come from .env)")
    g.add_argument("--url", help="override HA_URL")
    g.add_argument("--token", help="override HA_TOKEN")
    g.add_argument("--insecure", action="store_true", default=None,
                   help="skip TLS verification (same as HA_VERIFY_SSL=false)")
    g.add_argument("--output-dir", help="override HA_OUTPUT_DIR")
    g.add_argument("--env-file", help="use this .env instead of the default one")


def load_settings(args: argparse.Namespace | None = None) -> Settings:
    """Load .env, then apply command-line overrides."""
    env_file = getattr(args, "env_file", None)
    if env_file:
        if not Path(env_file).is_file():
            sys.exit(f".env file not found: {env_file}")
        load_dotenv(env_file)
    else:
        # .env next to the scripts first, then the current directory
        for candidate in (Path(__file__).resolve().parent / ".env", Path.cwd() / ".env"):
            if candidate.is_file():
                load_dotenv(candidate)
                break

    url = getattr(args, "url", None) or os.environ.get("HA_URL", "").strip()
    token = getattr(args, "token", None) or os.environ.get("HA_TOKEN", "").strip()
    missing = [n for n, v in (("HA_URL", url), ("HA_TOKEN", token)) if not v]
    if missing:
        sys.exit(f"Missing {' and '.join(missing)}: set it in .env (see .env.example)")

    verify_ssl = _env_bool("HA_VERIFY_SSL", True)
    if getattr(args, "insecure", None):
        verify_ssl = False

    out = getattr(args, "output_dir", None) or os.environ.get("HA_OUTPUT_DIR", "").strip() or "output"
    output_dir = Path(out).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        timeout = float(os.environ.get("HA_TIMEOUT", "").strip() or 30)
    except ValueError:
        sys.exit("HA_TIMEOUT must be a number of seconds")

    return Settings(url=url, token=token, verify_ssl=verify_ssl, output_dir=output_dir, timeout=timeout)


class HA:
    """Minimal Home Assistant WebSocket API client."""

    def __init__(self, settings: Settings):
        url = settings.url.rstrip("/")
        if url.startswith("http"):
            url = "ws" + url[4:]
        if not url.endswith("/api/websocket"):
            url += "/api/websocket"
        self.url = url
        self.settings = settings
        self.version: str | None = None
        self._id = 0

    async def __aenter__(self) -> "HA":
        ctx = None
        if self.url.startswith("wss"):
            ctx = ssl.create_default_context()
            if not self.settings.verify_ssl:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
        try:
            self.ws = await asyncio.wait_for(
                websockets.connect(self.url, max_size=None, ssl=ctx), self.settings.timeout
            )
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as err:
            sys.exit(f"Cannot connect to {self.url}: {err or type(err).__name__}")
        msg = await self._recv()
        if msg.get("type") != "auth_required":
            raise RuntimeError(f"Unexpected greeting: {msg}")
        await self.ws.send(json.dumps({"type": "auth", "access_token": self.settings.token}))
        msg = await self._recv()
        if msg.get("type") != "auth_ok":
            await self.ws.close()
            sys.exit(f"Authentication failed - check HA_TOKEN ({msg.get('message', msg)})")
        self.version = msg.get("ha_version")
        print(f"Connected to Home Assistant {self.version} at {self.settings.url}")
        return self

    async def __aexit__(self, *exc) -> None:
        await self.ws.close()

    async def _recv(self) -> dict:
        return json.loads(await asyncio.wait_for(self.ws.recv(), self.settings.timeout))

    async def call(self, type_: str, **payload) -> Any:
        """Send one command and return its result; raises RuntimeError on an HA error."""
        self._id += 1
        mid = self._id
        await self.ws.send(json.dumps({"id": mid, "type": type_, **payload}))
        while True:
            msg = await self._recv()
            if msg.get("id") == mid and msg.get("type") == "result":
                if not msg.get("success"):
                    raise RuntimeError(f"{type_} {payload}: {msg.get('error')}")
                return msg.get("result")
