"""Client for the UniKey cloud service that runs the Autoslide app.

The identifiers below are the public ones that Autoslide's own web app sends
from every visitor's browser. They identify the app, not a person.
"""

from __future__ import annotations

import asyncio
import base64
from collections import deque
from collections.abc import Callable
import hashlib
import hmac
import html
import json
import logging
import re
import secrets
import struct
import time
from typing import Any
from urllib.parse import quote, unquote, urlencode, urlsplit
import uuid

import aiohttp
from yarl import URL

_LOGGER = logging.getLogger(__name__)

CLIENT_ID = "15e49420-96e0-47c8-9a26-fb3d7b29cf99"
CLIENT_SECRET = (
    "MQBlAGIANwBkAGIANgBjAC0AMgA1AGEAYQAtADQANAA2AGQALQA4ADYANQAxAC0A"
    "MABhAGEANwAyAGUANgAxADEANQA3ADMA"
)
TENANT_ID = "78dfe1e7-d3f1-4618-a5ec-23122d89fa32"
TENANT_CODE = "AUS"
REDIRECT_URI = "https://aus-prd-web.unikey.com/#/token"
SCOPE = "openid email profile identity.api tumbler.api tumbler.ws offline_access"

IDENTITY_URL = "https://identity.unikey.com"
API_URL = "https://resi-prd-api.unikey.com"
WS_URL = "wss://resi-prd-ws.unikey.com"

# Autoslide doors ignore UniKey's plain lock and unlock commands. The phone app
# changes numbered "device states" with this command instead.
COMMAND_UPDATE_STATE = 5

DEVICE_MODE = 200
DEVICE_DOOR = 203

MODE_AUTO = 0
MODE_HOLD_OPEN = 1
MODE_SECURE = 2
MODE_PET = 3

DOOR_CLOSE = 0
DOOR_OPEN = 1
DOOR_CLOSED = 2

STATE_UNKNOWN = "Unknown"
STATE_LOCKED = "Locked"
STATE_UNLOCKED = "Unlocked"
STATE_JAMMED = "BoltJam"
STATE_LOCKED_JAMMED = "LockedBoltJam"
STATE_UNLOCKED_JAMMED = "UnlockedBoltJam"

# The websocket sends numbers where the REST API sends names.
STATE_CODES = {
    0: STATE_UNKNOWN,
    1: STATE_LOCKED,
    2: STATE_UNLOCKED,
    8: STATE_JAMMED,
    9: STATE_LOCKED_JAMMED,
    10: STATE_UNLOCKED_JAMMED,
}

COMMAND_COMPLETE = 5
COMMAND_CANCELLED = 6
COMMAND_FINISHED = (COMMAND_COMPLETE, COMMAND_CANCELLED)

CANCEL_REASONS = {
    1: "replaced by a newer command",
    2: "timed out",
    3: "error",
    4: "door unavailable",
    5: "communication error",
    6: "door not found over Bluetooth",
    7: "not authorized",
    8: "door disconnected too quickly",
    9: "communication stalled",
    10: "gateway Bluetooth error",
    11: "gateway has no key for this door",
    12: "gateway does not know this door",
    13: "gateway unavailable",
    14: "gateway could not reach the door over Bluetooth",
    15: "gateway busy",
    16: "door busy",
}

TIMEOUT = aiohttp.ClientTimeout(total=30)
MAX_BACKOFF = 300


class AutoslideError(Exception):
    """The service could not be reached or gave an unexpected answer."""


class AutoslideAuthError(AutoslideError):
    """The user has to sign in again."""


class AutoslideLoginBlocked(AutoslideError):
    """The sign-in page wants something only a person can do."""


class AutoslideBadLink(AutoslideError):
    """The pasted address does not belong to this sign-in."""


def read_state(door: dict[str, Any], state_type: int) -> int | None:
    """Return one device state as a number."""
    for item in door.get("deviceStates") or []:
        if item.get("type") == state_type:
            try:
                return base64.b64decode(item["value"])[0]
            except (KeyError, IndexError, TypeError, ValueError):
                return None
    return None


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _device_certificate(device_id: str) -> str:
    """Build the device description that the web app sends at sign-in."""

    def field(tag: int, value: bytes) -> bytes:
        return struct.pack("<BH", tag, len(value)) + value

    def guid(value: str) -> bytes:
        return uuid.UUID(value).bytes_le[::-1]

    now = int(time.time())
    return base64.b64encode(
        bytes([17, 1, 0, 1, 19, 1, 0, 1, 16, 1, 0, 48])
        + field(18, struct.pack("<I", 1))
        + field(20, struct.pack("<I", now))
        + field(21, struct.pack("<I", now))
        + field(22, struct.pack("<I", now + 86400))
        + bytes([48, 1, 0, 6])
        + field(49, bytes(16))
        + field(50, guid(device_id))
        + field(53, secrets.token_bytes(32))
        + field(54, secrets.token_bytes(32))
    ).decode()


def _token_claims(token: str) -> dict[str, Any]:
    """Read a token that came straight from the server over TLS."""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as err:
        raise AutoslideError("The service returned an unreadable token") from err


def _form_fields(page: str, action: str) -> dict[str, str] | None:
    """Return the named inputs of the form that posts to action."""
    for form in re.finditer(
        r"<form\b([^>]*)>(.*?)</form>", page, re.DOTALL | re.IGNORECASE
    ):
        target = re.search(r'action="([^"]*)"', form[1], re.IGNORECASE)
        if not target or urlsplit(html.unescape(target[1])).path.lower() != action:
            continue
        fields: dict[str, str] = {}
        for tag in re.findall(r"<input\b[^>]*>", form[2], re.DOTALL | re.IGNORECASE):
            name = re.search(r'\bname="([^"]*)"', tag)
            value = re.search(r'\bvalue="([^"]*)"', tag)
            if name:
                fields[name[1]] = html.unescape(value[1]) if value else ""
        return fields
    return None


class AutoslideApi:
    """Talk to the Autoslide cloud for one account."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        device_id: str,
        refresh_token: str | None = None,
        on_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        self._session = session
        self._device_id = device_id
        self._refresh_token = refresh_token
        self._on_refresh_token = on_refresh_token
        self._access_token: str | None = None
        self._expires_at = 0.0
        self._token_lock = asyncio.Lock()
        self._verifier = ""
        self._state = ""
        self.user_id: str | None = None
        self.username: str | None = None
        self.connected = False
        self.recent_messages: deque[dict[str, Any]] = deque(maxlen=50)

    @property
    def refresh_token(self) -> str | None:
        """Return the newest refresh token."""
        return self._refresh_token

    # ---- signing in -------------------------------------------------------

    async def login(self, username: str, password: str) -> None:
        """Sign in once, the way the web app does. The password is not kept."""
        try:
            await self._login(username, password)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AutoslideError(f"Sign-in failed: {type(err).__name__}") from err

    def sign_in_url(self) -> URL:
        """Return the sign-in page address, for this client to use or a person to open."""
        self._verifier = _b64url(secrets.token_bytes(48))
        self._state = secrets.token_hex(16)
        acr = [
            f"appId:{CLIENT_ID}",
            f"tenant:{TENANT_ID}",
            f"tenantCode:{TENANT_CODE}",
            f"tenantClientId:{CLIENT_ID}",
            "loginContext:Web",
            "deviceType:Browser",
            "deviceName:Home-Assistant",
            "deviceMake:Home-Assistant",
            "deviceModel:Home-Assistant",
            "deviceVersion:rp-1.6.12",
            f"staticDeviceId:{self._device_id}",
            f"deviceCertificate:{_device_certificate(self._device_id)}",
            "isDark:false",
        ]
        return URL(f"{IDENTITY_URL}/connect/authorize").with_query(
            {
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
                "response_type": "code",
                "scope": SCOPE,
                "state": self._state,
                "code_challenge": _b64url(
                    hashlib.sha256(self._verifier.encode()).digest()
                ),
                "code_challenge_method": "S256",
                "prompt": "login",
                "response_mode": "query",
                "acr_values": "\n    " + "\n    ".join(acr),
            }
        )

    async def _login(self, username: str, password: str) -> None:
        page, _ = await self._browse("GET", self.sign_in_url())

        # The first page offers Apple or email. Choose email if asked.
        fields = _form_fields(page, "/account/login")
        if fields is None and (choice := _form_fields(page, "/account/loginlocal")):
            page, _ = await self._browse(
                "POST", URL(f"{IDENTITY_URL}/account/loginlocal"), choice
            )
            fields = _form_fields(page, "/account/login")
        if fields is None:
            raise AutoslideLoginBlocked("The sign-in page has changed")

        fields |= {"Username": username, "Password": password, "login": ""}
        page, done = await self._browse(
            "POST", URL(f"{IDENTITY_URL}/account/login"), fields
        )
        if done is None:
            if "g-recaptcha" in page:
                raise AutoslideLoginBlocked("The service is asking for a captcha")
            if _form_fields(page, "/account/login") is not None:
                raise AutoslideAuthError("Wrong email or password")
            raise AutoslideLoginBlocked("The service wants an extra sign-in step")

        await self._finish(done)

    async def finish_in_browser(self, address: str) -> None:
        """Finish a sign-in that a person did in a browser, from the final address."""
        try:
            await self._finish(address)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AutoslideError(f"Sign-in failed: {type(err).__name__}") from err

    async def _finish(self, address: str) -> None:
        # The code can sit in the query, after the '#', or inside a "continue" link.
        for _ in range(3):
            address = unquote(address)
        code = re.search(r"[?&]code=([\w-]+)", address)
        state = re.search(r"[?&]state=(\w+)", address)
        if not code or not state or state[1] != self._state:
            raise AutoslideBadLink("That address is not from this sign-in")
        await self._request_token(
            {
                "grant_type": "authorization_code",
                "code": code[1],
                "code_verifier": self._verifier,
                "redirect_uri": REDIRECT_URI,
            }
        )

    async def _browse(
        self, method: str, url: URL, data: dict[str, str] | None = None
    ) -> tuple[str, str | None]:
        """Follow redirects by hand; return the page, or the final app address."""
        for _ in range(10):
            async with self._session.request(
                method, url, data=data, allow_redirects=False, timeout=TIMEOUT
            ) as resp:
                location = resp.headers.get("Location")
                if resp.status not in (301, 302, 303, 307, 308) or not location:
                    if resp.status >= 400:
                        raise AutoslideError(f"Sign-in page returned {resp.status}")
                    return await resp.text(), None
                if location.startswith(REDIRECT_URI.split("#", maxsplit=1)[0]):
                    return "", location
                target = url.join(URL(location, encoded=True))
                if target.origin() != URL(IDENTITY_URL).origin():
                    raise AutoslideLoginBlocked("Sign-in moved to another site")
                method, url, data = "GET", target, None
        raise AutoslideError("Too many redirects while signing in")

    async def _request_token(self, data: dict[str, str]) -> None:
        async with self._session.post(
            f"{IDENTITY_URL}/connect/token",
            data={"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, **data},
            timeout=TIMEOUT,
        ) as resp:
            if resp.status in (400, 401):
                raise AutoslideAuthError("The sign-in has expired")
            if resp.status != 200:
                raise AutoslideError(f"Token request returned {resp.status}")
            body = await resp.json(content_type=None)
        claims = _token_claims(body["access_token"])
        if "id_token" in body:
            claims = _token_claims(body["id_token"]) | claims
        self._access_token = body["access_token"]
        self._expires_at = time.monotonic() + body.get("expires_in", 3600)
        self.user_id = claims["sub"]
        self.username = claims.get("username") or claims.get("email")
        new_token = body.get("refresh_token")
        if new_token and new_token != self._refresh_token:
            self._refresh_token = new_token
            # Tokens can be single-use, so save the new one before anything else.
            if self._on_refresh_token:
                self._on_refresh_token(new_token)

    async def _ensure_token(self, rejected: str | None = None) -> str:
        """Return a valid access token, renewing it if needed."""
        async with self._token_lock:
            if (
                self._access_token is None
                or self._access_token == rejected
                or time.monotonic() > self._expires_at - 120
            ):
                if not self._refresh_token:
                    raise AutoslideAuthError("Not signed in")
                await self._request_token(
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": self._refresh_token,
                    }
                )
            assert self._access_token
            return self._access_token

    # ---- requests ---------------------------------------------------------

    async def _nonce(self) -> str:
        async with self._session.post(
            f"{API_URL}/api/v2/nonces", json={}, timeout=TIMEOUT
        ) as resp:
            nonce = resp.headers.get("x-unikey-nonce")
            if resp.status >= 400 or not nonce:
                raise AutoslideError(f"Nonce request returned {resp.status}")
            return nonce

    async def _request(self, method: str, path: str, body: Any = None) -> Any:
        try:
            token = await self._ensure_token()
            for attempt in range(2):
                async with self._session.request(
                    method,
                    f"{API_URL}/api/v2{path.format(user=self.user_id)}",
                    json=body,
                    timeout=TIMEOUT,
                    headers={
                        "Accept": "application/json",
                        "Authorization": f"Bearer {token}",
                        "X-unikey-context": "Web",
                        "X-unikey-brand": TENANT_CODE,
                        "X-unikey-nonce": await self._nonce(),
                        "X-unikey-cnonce": base64.b64encode(
                            secrets.token_bytes(64)
                        ).decode(),
                    },
                ) as resp:
                    if resp.status in (401, 403) and attempt == 0:
                        token = await self._ensure_token(rejected=token)
                        continue
                    if resp.status >= 400:
                        substatus = resp.headers.get("x-unikey-response-substatuscode")
                        if str(substatus).lower() in ("1140", "device_disabled"):
                            raise AutoslideAuthError("This sign-in was turned off")
                        raise AutoslideError(
                            f"Service returned {resp.status} (code {substatus})",
                        )
                    text = await resp.text()
                    return json.loads(text) if text.strip() else None
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AutoslideError(f"Request failed: {type(err).__name__}") from err

    async def get_doors(self) -> dict[str, dict[str, Any]]:
        """Return every door on the account, by id."""
        data = await self._request("GET", "/users/{user}/locks")
        return {door["id"]: door for door in (data or {}).get("locks") or []}

    async def update_state(self, door_id: str, state_type: int, value: int) -> None:
        """Change one device state through the gateway."""
        encoded = base64.b64encode(bytes([value])).decode()
        await self._request(
            "POST",
            f"/users/{{user}}/locks/{door_id}/commands",
            {
                "command": COMMAND_UPDATE_STATE,
                "deviceStates": [{"type": state_type, "value": encoded}],
            },
        )

    # ---- live updates -----------------------------------------------------

    async def listen(
        self,
        on_message: Callable[[dict[str, Any]], None],
        on_connect: Callable[[], None],
    ) -> None:
        """Stay connected for live updates until cancelled or signed out."""
        failures = 0
        while True:
            try:
                async with self._session.ws_connect(
                    await self._websocket_url(), heartbeat=30
                ) as ws:
                    self.connected = True
                    failures = 0
                    on_connect()
                    async for msg in ws:
                        if msg.type is aiohttp.WSMsgType.TEXT:
                            self._handle(msg.data, on_message)
            except AutoslideAuthError:
                raise
            except (aiohttp.ClientError, TimeoutError, AutoslideError) as err:
                # The address holds the access token, so never log the error text.
                _LOGGER.debug("Live connection failed: %s", type(err).__name__)
            finally:
                self.connected = False
            failures += 1
            await asyncio.sleep(min(MAX_BACKOFF, 5 * 2 ** min(failures, 6)))

    def _handle(self, raw: str, on_message: Callable[[dict[str, Any]], None]) -> None:
        try:
            message = json.loads(raw)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        self.recent_messages.append({"received": time.time(), "message": message})
        data = message.get("messageData")
        if message.get("messageType") == "LockStatus" and isinstance(data, dict):
            on_message(data)

    async def _websocket_url(self) -> URL:
        token = await self._ensure_token()
        nonce = await self._nonce()
        cnonce = base64.b64encode(secrets.token_bytes(64)).decode()
        proof = hmac.new(
            base64.b64decode(CLIENT_SECRET),
            base64.b64decode(nonce) + base64.b64decode(cnonce),
            hashlib.sha512,
        ).digest()
        # Everything is percent-encoded, because '+' would be read as a space.
        query = {
            "Authorization": f"Bearer {token}",
            "X-unikey-context": "web",
            "X-unikey-cnonce": cnonce,
            "X-unikey-nonce": nonce,
            "X-unikey-request-verification": base64.b64encode(proof).decode(),
            "X-unikey-message-content-type": "application/json",
        }
        encoded = urlencode(query, quote_via=quote, safe="")
        return URL(f"{WS_URL}/v3/web/{self.user_id}?{encoded}", encoded=True)
