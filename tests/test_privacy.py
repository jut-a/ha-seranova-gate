"""What other Home Assistant users can read, and what stays with administrators.

- Entities (state and attributes) and the seranova_gate_event bus event carry phone
  numbers and the IMEI masked to their last three digits; so does a state restored
  from a version that stored them in full.
- The event log keeps the full text, and seranova_gate.get_events is for
  administrators (and automations, which run without a user).

Needs Home Assistant's test kit (pytest-homeassistant-custom-component).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER  # noqa: E402
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD  # noqa: E402
from homeassistant.core import Context, HomeAssistant, State  # noqa: E402
from homeassistant.exceptions import Unauthorized  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from pytest_homeassistant_custom_component.common import (  # noqa: E402
    MockConfigEntry,
    async_capture_events,
    mock_restore_cache_with_extra_data,
)

from custom_components.seranova_gate.api import SeranovaWebApi  # noqa: E402
from custom_components.seranova_gate.const import (  # noqa: E402
    CONF_APP_KEY,
    CONF_IMEI,
    CONF_SYSTEM_NAME,
    CONF_USER_CODE,
    DOMAIN,
    EVENT_DEVICE,
)
from custom_components.seranova_gate.hub import SeranovaHub  # noqa: E402

IMEI = "864000000000000"
PHONE = "+10000000123"
PHONE_DIGITS = "10000000"  # what must never show: everything but the last three digits
MASKED = "+********123"

CALL_EVENT = {
    "CMD": 14,
    "UID": IMEI,
    "EVENT": {
        "CID": "142200001",
        "TIME": 1_794_000_000,
        "TXT": f"Object Name\nAccess Gained by\nJohn\nUser 1\nTel:{PHONE}\n",
    },
}
TEST_EVENT = {
    "CMD": 14,
    "UID": IMEI,
    "EVENT": {
        "CID": "160200000",
        "TIME": 1_794_000_060,
        "TXT": (
            "Object Name\nPeriodic Test\nSystem State: SLEEP\n"
            f"GSM Signal: 100% IMEI:{IMEI} HW:PROGATE FW:052502131936\n"
        ),
    },
}
LAST_EVENT = "sensor.gate_last_event"
EVENT_ENTITY = "event.gate_event"


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration from custom_components/."""


async def setup_gate(hass: HomeAssistant) -> tuple[MockConfigEntry, SeranovaHub]:
    """Set the entry up for real (entities, actions) with the cloud left out."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Gate",
        unique_id=IMEI,
        data={
            CONF_EMAIL: "john@example.com",
            CONF_PASSWORD: "pw",
            CONF_IMEI: IMEI,
            CONF_APP_KEY: "123456",
            CONF_USER_CODE: "1234",
            CONF_SYSTEM_NAME: "Gate",
        },
    )
    entry.add_to_hass(hass)
    with (
        patch.object(SeranovaWebApi, "login", AsyncMock(return_value="token")),
        patch.object(SeranovaHub, "async_run", AsyncMock()),
        patch.object(SeranovaHub, "async_wait_ready", AsyncMock()),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{IMEI}_last_event") == LAST_EVENT
    assert registry.async_get_entity_id("event", DOMAIN, f"{IMEI}_event") == EVENT_ENTITY
    return entry, entry.runtime_data


def everything_readable(hass: HomeAssistant) -> str:
    """Every state and attribute of every entity, as one string."""
    return str([state.as_dict() for state in hass.states.async_all()])


async def test_entities_and_bus_event_carry_the_masked_number(hass: HomeAssistant) -> None:
    entry, hub = await setup_gate(hass)
    fired = async_capture_events(hass, EVENT_DEVICE)

    hub._handle_frames([CALL_EVENT])
    await hass.async_block_till_done()

    sensor = hass.states.get(LAST_EVENT)
    assert sensor.state == f"Access Gained by John (User 1 Tel:{MASKED})"
    assert sensor.attributes["subject"] == "John"
    event = hass.states.get(EVENT_ENTITY)
    assert event.attributes["event_type"] == "access_granted"
    assert event.attributes["message"] == f"Access Gained by John (User 1 Tel:{MASKED})"
    assert event.attributes["subject_detail"] == f"User 1 Tel:{MASKED}"
    assert event.attributes["text"].endswith(f"Tel:{MASKED}")
    assert len(fired) == 1
    assert fired[0].data["subject_detail"] == f"User 1 Tel:{MASKED}"
    assert fired[0].data["message"] == f"Access Gained by John (User 1 Tel:{MASKED})"

    assert PHONE_DIGITS not in everything_readable(hass)
    assert PHONE_DIGITS not in str(fired[0].data)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_event_log_keeps_the_full_number(hass: HomeAssistant) -> None:
    entry, hub = await setup_gate(hass)
    hub._handle_frames([CALL_EVENT])
    assert hub.event_log[-1]["subject_detail"] == f"User 1 Tel:{PHONE}"
    assert hub.event_log[-1]["message"] == f"Access Gained by John (User 1 Tel:{PHONE})"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_test_event_does_not_put_the_imei_into_entities(hass: HomeAssistant) -> None:
    entry, hub = await setup_gate(hass)
    fired = async_capture_events(hass, EVENT_DEVICE)

    hub._handle_frames([TEST_EVENT])
    await hass.async_block_till_done()

    assert "IMEI:************000" in hass.states.get(LAST_EVENT).state
    assert "FW:052502131936" in hass.states.get(LAST_EVENT).state
    assert IMEI not in everything_readable(hass)
    assert IMEI not in str({**fired[0].data, "config_entry_id": ""})
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_state_stored_by_an_older_version_is_masked_on_restore(
    hass: HomeAssistant,
) -> None:
    """0.2.x stored the full number; a restart must not bring it back."""
    message = f"Access Gained by John (User 1 Tel:{PHONE})"
    attributes: dict[str, Any] = {
        "message": message,
        "subject": "John",
        "subject_detail": f"User 1 Tel:{PHONE}",
        "text": f"Object Name\nAccess Gained by\nJohn\nUser 1\nTel:{PHONE}",
        "cid": "142200001",
        "code": "422",
        "user_or_zone": 1,
    }
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State(LAST_EVENT, message, {"subject": "John", "code": "422"}),
                {"native_value": message, "native_unit_of_measurement": None},
            ),
            (
                State(EVENT_ENTITY, "2026-11-07T09:13:11.000+00:00"),
                {"last_event_type": "access_granted", "last_event_attributes": attributes},
            ),
        ),
    )

    entry, _ = await setup_gate(hass)

    assert hass.states.get(LAST_EVENT).state == f"Access Gained by John (User 1 Tel:{MASKED})"
    event = hass.states.get(EVENT_ENTITY)
    assert event.attributes["event_type"] == "access_granted"
    assert event.attributes["subject_detail"] == f"User 1 Tel:{MASKED}"
    assert event.attributes["cid"] == "142200001"
    assert PHONE_DIGITS not in everything_readable(hass)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_get_events_is_for_administrators(hass: HomeAssistant) -> None:
    entry, hub = await setup_gate(hass)
    hub._handle_frames([CALL_EVENT])
    # The first user Home Assistant creates is the owner (an administrator in any group).
    admin = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    guest = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
    assert not guest.is_admin

    async def get_events(context: Context | None) -> Any:
        return await hass.services.async_call(
            DOMAIN, "get_events", {}, blocking=True, return_response=True, context=context
        )

    with pytest.raises(Unauthorized):
        await get_events(Context(user_id=guest.id))

    # An administrator and an automation (no user) get the log, full number included.
    for context in (Context(user_id=admin.id), None):
        result = await get_events(context)
        assert result["count"] == 1
        assert result["events"][0]["subject_detail"] == f"User 1 Tel:{PHONE}"
    await hass.config_entries.async_unload(entry.entry_id)
