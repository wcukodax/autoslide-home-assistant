"""Sign in to Autoslide from the Home Assistant screens."""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
import logging
from typing import Any
import uuid

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    AutoslideApi,
    AutoslideAuthError,
    AutoslideBadLink,
    AutoslideError,
    AutoslideLoginBlocked,
)
from .const import CONF_DEVICE_ID, CONF_REFRESH_TOKEN, DOMAIN

_LOGGER = logging.getLogger(__name__)

PASSWORD_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="current-password"
            )
        ),
    }
)


CONF_ADDRESS = "address"
BROWSER_SCHEMA = vol.Schema({vol.Required(CONF_ADDRESS): TextSelector()})


class AutoslideConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle sign-in and signing in again."""

    VERSION = 1

    def __init__(self) -> None:
        """Start with a new device identity for this sign-in."""
        self._device_id = str(uuid.uuid4())
        self._browser_api: AutoslideApi | None = None
        self._browser_url = ""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask how the person signs in to the Autoslide app."""
        return self.async_show_menu(
            step_id="user", menu_options=["password", "browser"]
        )

    async def async_step_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in with an email and password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            # A separate session, so sign-in cookies stay out of the shared one.
            api = self._new_api()
            result = await self._finish(
                api,
                api.login(user_input[CONF_EMAIL], user_input[CONF_PASSWORD]),
                errors,
                "invalid_auth",
            )
            if result:
                return result
        return self.async_show_form(
            step_id="password",
            data_schema=self.add_suggested_values_to_schema(
                PASSWORD_SCHEMA, {CONF_EMAIL: (user_input or {}).get(CONF_EMAIL)}
            ),
            errors=errors,
        )

    async def async_step_browser(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the person sign in on Autoslide's own page, for example with Apple."""
        errors: dict[str, str] = {}
        if self._browser_api is None:
            self._browser_api = self._new_api()
            self._browser_url = str(self._browser_api.sign_in_url())
        if user_input is not None:
            result = await self._finish(
                self._browser_api,
                self._browser_api.finish_in_browser(user_input[CONF_ADDRESS]),
                errors,
                "link_expired",
            )
            if result:
                return result
        return self.async_show_form(
            step_id="browser",
            data_schema=BROWSER_SCHEMA,
            errors=errors,
            description_placeholders={"url": self._browser_url},
        )

    def _new_api(self) -> AutoslideApi:
        return AutoslideApi(async_create_clientsession(self.hass), self._device_id)

    async def _finish(
        self,
        api: AutoslideApi,
        sign_in: Awaitable[None],
        errors: dict[str, str],
        rejected: str,
    ) -> ConfigFlowResult | None:
        """Complete a sign-in, or put the reason it failed in errors."""
        try:
            await sign_in
            doors = await api.get_doors()
        except AutoslideAuthError:
            errors["base"] = rejected
        except AutoslideBadLink:
            errors["base"] = "bad_link"
        except AutoslideLoginBlocked as err:
            _LOGGER.warning("Autoslide sign-in stopped: %s", err)
            errors["base"] = "login_blocked"
        except AutoslideError as err:
            _LOGGER.warning("Autoslide sign-in failed: %s", err)
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error during Autoslide sign-in")
            errors["base"] = "unknown"
        else:
            data = {
                CONF_DEVICE_ID: self._device_id,
                CONF_REFRESH_TOKEN: api.refresh_token,
            }
            await self.async_set_unique_id(api.user_id)
            if self.source == SOURCE_REAUTH:
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                # Merge, so what was learned about the door is kept.
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), data_updates=data
                )
            self._abort_if_unique_id_configured()
            if doors:
                return self.async_create_entry(
                    title=api.username or "Autoslide", data=data
                )
            errors["base"] = "no_doors"
        return None

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Sign in again after the service ended the session."""
        return await self.async_step_user()
