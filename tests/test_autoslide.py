"""End-to-end tests against the stand-in cloud."""

import asyncio
import json

import pytest
from yarl import URL

from custom_components.autoslide.const import DOMAIN
from custom_components.autoslide.diagnostics import async_get_config_entry_diagnostics
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError

from .conftest import DOOR, EMAIL, PASSWORD

ENTITY = "lock.back_door"


async def wait_for(check):
    for _ in range(100):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


async def sign_in(hass, email=EMAIL, password=PASSWORD):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "password"}
    )
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": email, "password": password}
    )


@pytest.fixture
async def entry(hass, cloud):
    result = await sign_in(hass)
    assert result["type"] == "create_entry", result
    await wait_for(lambda: cloud.sockets)
    yield result["result"]
    if result["result"].state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(result["result"].entry_id)


async def test_sign_in_never_saves_password(hass, cloud, entry):
    assert entry.state is ConfigEntryState.LOADED
    assert PASSWORD not in json.dumps(dict(entry.data), ensure_ascii=False)
    assert entry.data["refresh_token"] == cloud.refresh  # newest one is saved
    assert hass.states.get(ENTITY).state == "locked"
    assert (await sign_in(hass))["reason"] == "already_configured"


async def test_wrong_password_is_tried_once(hass, cloud):
    result = await sign_in(hass, password="nope")
    assert result["errors"] == {"base": "invalid_auth"}
    assert cloud.logins == 1


@pytest.mark.parametrize("page", ['<div class="g-recaptcha"></div>', "Enter your code"])
async def test_extra_steps_are_reported(hass, cloud, page):
    cloud.page = page
    assert (await sign_in(hass))["errors"] == {"base": "login_blocked"}


async def call(hass, service, domain="lock", entity=ENTITY, **data):
    await hass.services.async_call(
        domain, service, {"entity_id": entity, **data}, blocking=True
    )


def state(hass, entity=ENTITY):
    return hass.states.get(entity).state


@pytest.fixture
async def ready(hass, cloud, entry):
    """A door that starts unlocked."""
    cloud.state = "Unlocked"
    await entry.runtime_data.async_refresh()
    return entry


async def test_lock_and_unlock(hass, cloud, ready):
    cloud.auto_reply = False
    await call(hass, "lock")
    assert cloud.commands[-1] == (
        DOOR,
        {"command": 5, "deviceStates": [{"type": 200, "value": "Ag=="}]},
    )
    assert state(hass) == "locking"
    # As logged: the command completes about a second before the bolt moves.
    await cloud.push(2, status=5)
    assert state(hass) == "locking"
    await cloud.push(1)
    assert state(hass) == "locked"
    cloud.auto_reply, cloud.state, cloud.mode = True, "Locked", 2
    await call(hass, "unlock")
    await wait_for(lambda: state(hass) == "unlocked")
    assert cloud.mode == 0
    await cloud.push(8)
    assert state(hass) == "jammed"


async def test_modes(hass, cloud, ready):
    mode, door = "select.back_door_mode", "cover.back_door_door"
    assert state(hass, mode) == "auto" and state(hass, door) == "closed"
    for option, value, position in (
        ("pet", 3, "closed"),
        ("hold_open", 1, "open"),
        ("secure", 2, "closed"),
        ("auto", 0, "closed"),
    ):
        await call(hass, "select_option", "select", mode, option=option)
        await wait_for(lambda want=option: state(hass, mode) == want)
        assert cloud.mode == value and state(hass, door) == position


async def test_hold_open_switch(hass, cloud, ready):
    switch, door = "switch.back_door_hold_open", "cover.back_door_door"
    assert state(hass, switch) == "off"
    await call(hass, "turn_on", "switch", switch)
    await wait_for(lambda: state(hass, switch) == "on" and state(hass, door) == "open")
    assert cloud.mode == 1
    await call(hass, "turn_off", "switch", switch)
    await wait_for(lambda: state(hass, switch) == "off")
    assert cloud.mode == 0
    # Closing a held-open door ends the hold.
    await call(hass, "turn_on", "switch", switch)
    await wait_for(lambda: state(hass, door) == "open")
    await call(hass, "close_cover", "cover", door)
    await wait_for(lambda: state(hass, door) == "closed")
    assert cloud.mode == 0


@pytest.mark.parametrize("start", [0, 3])
async def test_open_and_close(hass, cloud, ready, monkeypatch, start):
    """Opening must always end in the mode the door was in before."""
    monkeypatch.setattr("custom_components.autoslide.coordinator.OPEN_FOR", 0.2)
    cloud.open_with = None  # as the real door: direct open commands do nothing
    cloud.mode, door = start, "cover.back_door_door"
    await cloud.push(None)
    await call(hass, "open_cover", "cover", door)
    await wait_for(lambda: state(hass, door) == "open")
    assert cloud.mode == 1
    await wait_for(lambda: cloud.mode == start and state(hass, door) == "closed")


async def test_cancelled_command(hass, cloud, ready, caplog):
    cloud.auto_reply = False
    await call(hass, "lock")
    await cloud.push(2, status=6, reason=13)
    assert state(hass) == "unlocked"
    assert "gateway unavailable" in caplog.text


async def test_failed_command_is_shown(hass, cloud, ready):
    cloud.command_status = 500
    with pytest.raises(HomeAssistantError):
        await call(hass, "lock")
    assert state(hass) == "unlocked"


async def test_unknown_and_odd_messages(hass, cloud, entry):
    await cloud.push(0)
    assert hass.states.get(ENTITY).state == "locked"
    for raw in (
        "junk",
        "[]",
        '{"messageType":"LockStatus"}',
        '{"messageData":{"lockId":"x"}}',
    ):
        await cloud.sockets[-1].send_str(raw)
    await cloud.push(2)
    assert hass.states.get(ENTITY).state == "unlocked"


async def test_renews_rejected_token_and_saves_it(hass, cloud, entry):
    old = entry.data["refresh_token"]
    cloud.reject_access.add(f"Bearer {entry.runtime_data.api._access_token}")
    cloud.state = "Unlocked"
    await entry.runtime_data.async_refresh()
    assert hass.states.get(ENTITY).state == "unlocked"
    assert entry.data["refresh_token"] == cloud.refresh != old


async def test_expired_sign_in_asks_again(hass, cloud, entry):
    cloud.refresh = "revoked"
    cloud.reject_access.add(f"Bearer {entry.runtime_data.api._access_token}")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    flow = hass.config_entries.flow.async_progress()[0]
    assert flow["context"]["source"] == "reauth"
    await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "password"}
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": EMAIL, "password": PASSWORD}
    )
    assert result["reason"] == "reauth_successful"
    await wait_for(lambda: hass.states.get(ENTITY).state == "locked")


async def test_reconnects(hass, cloud, entry, monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(
        "custom_components.autoslide.api.asyncio.sleep", lambda s: real(min(s, 0.02))
    )
    await cloud.sockets[-1].close()
    await wait_for(lambda: len(cloud.sockets) == 2)


async def test_diagnostics_hide_private_details(hass, cloud, entry):
    await cloud.push(37)
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    assert "37" in text and "RemoteLock" in text
    for private in (EMAIL, "Back Door", DOOR, cloud.refresh):
        assert private not in text


async def test_unload(hass, cloud, ready):
    entry = ready
    cloud.auto_reply = False
    await call(hass, "lock")
    assert await hass.config_entries.async_unload(entry.entry_id)
    await wait_for(lambda: cloud.sockets[-1].closed)


@pytest.mark.parametrize(
    "shape",
    [
        "https://aus-prd-web.unikey.com/#/token?code={c}&scope=openid&state={s}",
        "https://aus-prd-web.unikey.com/?code={c}&state={s}#/token",
        "https://aus-prd-web.unikey.com/#/login?continue=%2Ftoken%3Fcode%3D{c}%26state%3D{s}",
    ],
)
async def test_apple_sign_in(hass, cloud, shape):
    flows = hass.config_entries.flow
    flow = await flows.async_init(DOMAIN, context={"source": "user"})
    form = await flows.async_configure(flow["flow_id"], {"next_step_id": "browser"})
    url = URL(form["description_placeholders"]["url"])
    assert not set(str(url)) & set("() \n")  # would break the link on screen
    cloud.challenge = url.query["code_challenge"]

    async def paste(code, state):
        return await flows.async_configure(
            flow["flow_id"], {"address": shape.format(c=code, s=state)}
        )

    good = url.query["state"]
    assert (await paste("C0", "other"))["errors"] == {"base": "bad_link"}
    assert (await paste("C9", good))["errors"] == {"base": "link_expired"}
    result = await paste("C0", good)
    assert result["type"] == "create_entry" and result["title"] == EMAIL
    await wait_for(lambda: cloud.sockets)
    assert hass.states.get(ENTITY).state == "locked"
    await hass.config_entries.async_unload(result["result"].entry_id)
