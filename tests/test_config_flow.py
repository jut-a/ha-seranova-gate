"""The App Key and the user code never appear on screen.

Setup asks for both in password fields and fills neither in; reconfigure shows no
stored secret and keeps the stored one when its field is left empty.

Needs Home Assistant's test kit (pytest-homeassistant-custom-component).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.config_entries import SOURCE_USER  # noqa: E402
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from homeassistant.helpers.selector import TextSelector, TextSelectorType  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402
import voluptuous as vol  # noqa: E402

from custom_components.seranova_gate.config_flow import SeranovaConfigFlow  # noqa: E402
from custom_components.seranova_gate.const import (  # noqa: E402
    CONF_APP_KEY,
    CONF_IMEI,
    CONF_SYSTEM_NAME,
    CONF_USER_CODE,
    DOMAIN,
)

IMEI = "864000000000000"
STORED_PASSWORD = "stored-password"
STORED_APP_KEY = "111111"
STORED_USER_CODE = "2222"


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration from custom_components/."""


def fields(result: dict[str, Any]) -> dict[str, tuple[vol.Marker, Any]]:
    """The form's fields: name -> (required/optional marker, selector)."""
    schema = result["data_schema"].schema
    return {str(marker.schema): (marker, selector) for marker, selector in schema.items()}


def suggested(marker: vol.Marker) -> Any:
    return (marker.description or {}).get("suggested_value")


def is_password_field(selector: Any) -> bool:
    if not isinstance(selector, TextSelector):
        return False
    return selector.config.get("type") == TextSelectorType.PASSWORD


def stored_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Gate",
        unique_id=IMEI,
        data={
            CONF_EMAIL: "john@example.com",
            CONF_PASSWORD: STORED_PASSWORD,
            CONF_IMEI: IMEI,
            CONF_APP_KEY: STORED_APP_KEY,
            CONF_USER_CODE: STORED_USER_CODE,
            CONF_SYSTEM_NAME: "Gate",
        },
    )


async def test_setup_asks_for_the_codes_in_empty_password_fields(hass: HomeAssistant) -> None:
    # Whatever the account's system list holds, no code is filled in for the user.
    systems = [{"uid": IMEI, "SysName": "Gate", "appkey": "654321", "ucode": "4321"}]
    with patch.object(SeranovaConfigFlow, "_login", AsyncMock(return_value=("token", systems))):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: "john@example.com", CONF_PASSWORD: "pw"}
        )
    assert result["step_id"] == "pick"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"system": IMEI})
    assert result["step_id"] == "codes"

    form = fields(result)
    for name in (CONF_APP_KEY, CONF_USER_CODE):
        marker, selector = form[name]
        assert isinstance(marker, vol.Required), name
        assert is_password_field(selector), name
        assert suggested(marker) is None, name
    assert suggested(form[CONF_SYSTEM_NAME][0]) == "Gate"

    with patch.object(SeranovaConfigFlow, "_probe", AsyncMock(return_value="ok")) as probe:
        with patch("custom_components.seranova_gate.async_setup_entry", return_value=True):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_APP_KEY: "123456", CONF_USER_CODE: "1234"}
            )
            await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_APP_KEY] == "123456"
    assert result["data"][CONF_USER_CODE] == "1234"
    probe.assert_awaited_once_with(IMEI, "123456", "1234")


async def test_setup_error_does_not_put_the_codes_back(hass: HomeAssistant) -> None:
    """The form shown again after an error keeps the IMEI and the name, not the codes."""
    with patch.object(SeranovaConfigFlow, "_login", AsyncMock(return_value=("token", []))):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: "john@example.com", CONF_PASSWORD: "pw"}
        )
    assert result["step_id"] == "codes"  # no systems on the account: the IMEI is typed in

    typed = {CONF_APP_KEY: "123456", CONF_USER_CODE: "1234", CONF_SYSTEM_NAME: "Gate"}
    attempts = [
        ({CONF_IMEI: "86400000000000"}, None, {CONF_IMEI: "invalid_imei"}),
        ({CONF_IMEI: IMEI}, "bad_app_key", {CONF_APP_KEY: "invalid_app_key"}),
        ({CONF_IMEI: IMEI}, "cannot_connect", {"base": "cannot_connect"}),
        ({CONF_IMEI: IMEI, CONF_APP_KEY: "  "}, None, {CONF_APP_KEY: "invalid_app_key"}),
    ]
    for extra, outcome, errors in attempts:
        with patch.object(SeranovaConfigFlow, "_probe", AsyncMock(return_value=outcome)):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {**typed, **extra}
            )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == errors
        form = fields(result)
        assert suggested(form[CONF_APP_KEY][0]) is None
        assert suggested(form[CONF_USER_CODE][0]) is None
        assert suggested(form[CONF_IMEI][0]) == extra[CONF_IMEI]
        assert suggested(form[CONF_SYSTEM_NAME][0]) == "Gate"


async def test_reconfigure_shows_no_stored_secret(hass: HomeAssistant) -> None:
    entry = stored_entry()
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    form = fields(result)
    for name in (CONF_PASSWORD, CONF_APP_KEY, CONF_USER_CODE):
        marker, selector = form[name]
        assert isinstance(marker, vol.Optional), name
        assert is_password_field(selector), name
        assert suggested(marker) is None, name
    shown = [suggested(marker) for marker, _ in form.values()]
    for secret in (STORED_PASSWORD, STORED_APP_KEY, STORED_USER_CODE):
        assert secret not in shown


@pytest.mark.parametrize(
    ("entered", "expected_key"),
    [
        ({}, STORED_APP_KEY),
        ({CONF_APP_KEY: "  "}, STORED_APP_KEY),
        ({CONF_APP_KEY: "333333"}, "333333"),
    ],
    ids=["left empty keeps the stored key", "only spaces keeps it too", "a new key replaces it"],
)
async def test_reconfigure_app_key(
    hass: HomeAssistant, entered: dict[str, str], expected_key: str
) -> None:
    entry = stored_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)

    with (
        patch.object(SeranovaConfigFlow, "_login", AsyncMock(return_value=("token", []))),
        patch.object(SeranovaConfigFlow, "_probe", AsyncMock(return_value="ok")) as probe,
        patch("custom_components.seranova_gate.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_EMAIL: "john@example.com", CONF_SYSTEM_NAME: "Gate", **entered},
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    probe.assert_awaited_once_with(IMEI, expected_key, STORED_USER_CODE)
    assert entry.data[CONF_APP_KEY] == expected_key
    assert entry.data[CONF_USER_CODE] == STORED_USER_CODE
    assert entry.data[CONF_PASSWORD] == STORED_PASSWORD
