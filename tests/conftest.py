"""A stand-in for the Autoslide cloud, so tests never touch the real one."""

import asyncio
import base64
import hashlib
import hmac
import html
import json
from urllib.parse import urlencode

from aiohttp import CookieJar, WSMsgType, web
from aiohttp.test_utils import TestServer
import pytest

from custom_components.autoslide import api, config_flow
from homeassistant.helpers.aiohttp_client import async_create_clientsession

EMAIL, PASSWORD = "me@example.com", "p&ss+w%rd-é"
DOOR = "door-1"


def jwt(**claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=")
    return f"h.{body.decode()}.s"


class FakeCloud:
    """Check requests the way the real service does."""

    def __init__(self):
        self.state = "Locked"
        self.commands, self.sockets, self.nonces = [], [], set()
        self.refresh, self.count = None, 0
        self.challenge = self.oauth_state = None
        self.page = None
        self.reject_access = set()
        self.command_status = 200
        self.logins = 0
        self.tasks = []
        self.field = "deviceStates"
        self.mode, self.position = 0, 2
        self.closes_itself = True
        self.last_body = None
        self.show_details = False
        self.open_with = (203, 1)
        self.detail_states = None
        self.reject_unknown = False
        self.auto_reply = True

    def form(self, action, extra=""):
        blob = html.escape(json.dumps({"ReturnUrl": "/connect/authorize/callback"}))
        return (
            f'<form action="{action}" method="post"><input type="hidden" '
            f'name="SerializedClient" value="{blob}" />{extra}'
            '<input name="__RequestVerificationToken" type="hidden" value="T0" /></form>'
        )

    async def authorize(self, req):
        q = req.query
        assert q["client_id"] == api.CLIENT_ID and "tenantCode:AUS" in q["acr_values"]
        assert q["code_challenge_method"] == "S256"
        self.challenge, self.oauth_state = q["code_challenge"], q["state"]
        resp = web.Response(
            status=302, headers={"Location": "/Account/Login?x=%2Fa%252F"}
        )
        resp.set_cookie("session", "s1")
        return resp

    def html(self, text):
        return web.Response(text=text, content_type="text/html")

    async def choose(self, req):
        assert req.cookies["session"] == "s1"
        return self.html(
            self.form("/account/signin-apple") + self.form("/account/loginlocal")
        )

    async def loginlocal(self, req):
        assert json.loads((await req.post())["SerializedClient"])["ReturnUrl"]
        return self.html(
            self.form(
                "/account/login", '<input name="Username"><input name="Password">'
            )
            + self.form("/account/passwordreset")
        )

    async def login(self, req):
        self.logins += 1
        form = await req.post()
        assert form["__RequestVerificationToken"] == "T0"
        if self.page:
            return self.html(self.page)
        if (form["Username"], form["Password"]) != (EMAIL, PASSWORD):
            return self.html(self.form("/account/login"))
        return web.Response(
            status=302, headers={"Location": "/connect/authorize/callback"}
        )

    async def callback(self, req):
        q = urlencode({"code": "C0", "state": self.oauth_state})
        return web.Response(
            status=302,
            headers={"Location": f"https://aus-prd-web.unikey.com/?{q}#/token"},
        )

    async def token(self, req):
        form = await req.post()
        assert form["client_secret"] == api.CLIENT_SECRET
        if form.get("code") == "C9":
            return web.json_response({"error": "invalid_grant"}, status=400)
        if form["grant_type"] == "authorization_code":
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            assert api._b64url(digest) == self.challenge and form["code"] == "C0"
        elif form["refresh_token"] != self.refresh:
            return web.json_response({"error": "invalid_grant"}, status=400)
        self.count += 1
        self.refresh = f"R{self.count}"
        access = jwt(sub="user-1", n=self.count)
        return web.json_response(
            {
                "access_token": access,
                "id_token": jwt(sub="user-1", username=EMAIL),
                "refresh_token": self.refresh,
                "expires_in": 3600,
            }
        )

    async def nonce(self, req):
        value = base64.b64encode(
            hashlib.sha512(str(len(self.nonces)).encode()).digest()
        )
        self.nonces.add(value.decode())
        return web.Response(status=201, headers={"x-unikey-nonce": value.decode()})

    def check(self, req):
        h = req.headers
        assert h["X-unikey-nonce"] in self.nonces and h["X-unikey-brand"] == "AUS"
        if h["Authorization"] in self.reject_access:
            raise web.HTTPForbidden

    async def locks(self, req):
        self.check(req)
        door = {
            "id": DOOR, "name": "Back Door", "brand": "AUS", "boltState": self.state,
            "firmwareVersion": "1.2", "deviceStates": self.states(), "permissions": [{"email": EMAIL}],
            "features": [{"feature": "RemoteLock", "available": True}],
        }  # fmt: skip
        return web.json_response({"locks": [door]})

    def states(self):
        def b64(n):
            return base64.b64encode(bytes([n])).decode()

        return [
            {"type": 200, "value": b64(self.mode)},
            {"type": 203, "value": b64(self.position)},
        ]

    async def command(self, req):
        """Act as the real door did in the log: plain lock commands always fail."""
        self.check(req)
        body = await req.json()
        self.commands.append((req.match_info["door"], body))
        if self.command_status != 200:
            return web.Response(status=self.command_status)
        change = body.get(self.field)
        if self.reject_unknown and not change:
            return web.json_response({"errors": {"x": ["required"]}}, status=400)
        if self.auto_reply:
            self.tasks.append(
                asyncio.get_running_loop().create_task(
                    self.act(body["command"], change)
                )
            )
        return web.json_response({"id": "cmd-1", "type": body["command"]})

    async def act(self, kind, change):
        await self.push(None, status=4, kind=kind)
        if kind != 5:
            await self.push(None, status=6, reason=5, kind=kind)
            return
        for item in change or []:
            value = base64.b64decode(item["value"])[0]
            if item["type"] == 200:
                self.mode = value
                self.position = 1 if value == 1 else 2
            elif (item["type"], value) == self.open_with:
                self.position = 1
            elif (item["type"], value) == (203, 0):
                self.position = 0
        await self.push(None, status=5, kind=kind)
        if change:
            self.state = "Locked" if self.mode in (2, 3) else "Unlocked"
            await self.push(None)
            if self.mode != 1 and self.position == 1 and self.closes_itself:
                await asyncio.sleep(0.3)
                if self.mode != 1:
                    self.position = 2
                    await self.push(None)

    async def details(self, req):
        self.check(req)
        if not self.show_details:
            return web.Response(status=404)
        return web.json_response(
            {
                "id": req.match_info["cmd"],
                "userId": "user-1",
                self.field: self.detail_states or self.states(),
            }
        )

    async def ws(self, req):
        q = req.query
        assert q["Authorization"].startswith("Bearer h.")
        proof = hmac.new(
            base64.b64decode(api.CLIENT_SECRET),
            base64.b64decode(q["X-unikey-nonce"])
            + base64.b64decode(q["X-unikey-cnonce"]),
            hashlib.sha512,
        ).digest()
        assert q["X-unikey-request-verification"] == base64.b64encode(proof).decode()
        sock = web.WebSocketResponse()
        await sock.prepare(req)
        self.sockets.append(sock)
        async for msg in sock:
            assert msg.type is WSMsgType.TEXT
        return sock

    async def push(self, bolt, status=None, reason=0, kind=5):
        if bolt is None:
            bolt = {"Locked": 1, "Unlocked": 2}[self.state]
        command = None
        if status is not None:
            command = {
                "id": "cmd-1",
                "type": kind,
                "status": status,
                "cancelReason": reason,
            }
        await self.sockets[-1].send_json(
            {
                "messageType": "LockStatus",
                "messageData": {
                    "lockId": DOOR,
                    "boltState": bolt,
                    "deviceStates": self.states(),
                    "command": command,
                },
            }
        )
        await asyncio.sleep(0.05)


@pytest.fixture
async def cloud(hass, socket_enabled, monkeypatch):
    fake = FakeCloud()
    app = web.Application()
    app.add_routes(
        [
            web.get("/connect/authorize", fake.authorize),
            web.get("/connect/authorize/callback", fake.callback),
            web.get("/Account/Login", fake.choose),
            web.post("/account/loginlocal", fake.loginlocal),
            web.post("/account/login", fake.login),
            web.post("/connect/token", fake.token),
            web.post("/api/v2/nonces", fake.nonce),
            web.get("/api/v2/users/user-1/locks", fake.locks),
            web.post("/api/v2/users/user-1/locks/{door}/commands", fake.command),
            web.get("/api/v2/users/user-1/locks/{door}/commands/{cmd}", fake.details),
            web.get("/v3/web/user-1", fake.ws),
        ]
    )
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    base = f"http://127.0.0.1:{server.port}"
    # Cookies are normally refused for bare IP addresses; allow them here only.
    monkeypatch.setattr(
        config_flow,
        "async_create_clientsession",
        lambda hass: async_create_clientsession(
            hass, cookie_jar=CookieJar(unsafe=True)
        ),
    )
    monkeypatch.setattr(api, "IDENTITY_URL", base)
    monkeypatch.setattr(api, "API_URL", base)
    monkeypatch.setattr(api, "WS_URL", base)
    yield fake
    await asyncio.gather(*fake.tasks, return_exceptions=True)
    for sock in fake.sockets:
        await sock.close()
    await server.close()


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    return
