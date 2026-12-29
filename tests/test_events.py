"""CMD 14 event decoding (no Home Assistant needed)."""

from __future__ import annotations

from .conftest import load_pure

events = load_pure("events")

ACCESS = {
    "COPT": "…",
    "CID": "142200001",
    "TIME": 1767225600,
    "NOTE": "",
    "TXT": "Object Name\nAccess Gained by            \nJohn\nUser 1\n",
}


def test_access_granted_reads_like_the_web_app() -> None:
    event_type, attrs = events.parse_event(ACCESS)
    assert event_type == "access_granted"
    assert attrs["message"] == "Access Gained by John (User 1)"
    assert attrs["object"] == "Object Name"
    assert attrs["description"] == "Access Gained by"
    assert attrs["subject"] == "John"
    assert attrs["subject_detail"] == "User 1"
    assert attrs["code"] == "422"
    assert attrs["partition"] == 0
    assert attrs["user_or_zone"] == 1
    assert attrs["device_time"] == "2026-01-01T00:00:00+00:00"
    assert attrs["text"] == "Object Name\nAccess Gained by\nJohn\nUser 1"


def test_event_types_from_contact_id() -> None:
    assert events.event_type_for("1", 421) == "access_denied"
    assert events.event_type_for("1", 130) == "alarm"
    assert events.event_type_for("1", 301) == "trouble"
    assert events.event_type_for("1", 602) == "test"
    assert events.event_type_for("1", 401) == "event"
    assert events.event_type_for("3", 130) == "restore"
    assert events.event_type_for("R", 422) == "restore"
    assert events.event_type_for("", None) == "event"


def test_description_only_and_empty_events() -> None:
    _, attrs = events.parse_event({"CID": "130100003", "TXT": "Object Name\nZone alarm\n"})
    assert attrs["message"] == "Zone alarm"
    assert attrs["user_or_zone"] == 3

    event_type, attrs = events.parse_event({})
    assert event_type == "event"
    assert attrs["message"] == "Event"
    assert attrs["cid"] is None
    assert attrs["device_time"] is None


def test_cid_without_text_names_the_code() -> None:
    _, attrs = events.parse_event({"CID": "160200000"})
    assert attrs["message"] == "Contact ID 160200000"
    assert attrs["code"] == "602"


def test_out_of_range_time_is_dropped_not_raised() -> None:
    """datetime.fromtimestamp raises ValueError / OSError / OverflowError on these."""
    for stamp in (10**12, 10**18, 2**63):
        _, attrs = events.parse_event({**ACCESS, "TIME": stamp})
        assert attrs["device_time"] is None
        assert attrs["message"] == "Access Gained by John (User 1)"


# ---- phone numbers and the IMEI are masked for entities and the bus event -------

CALL = {
    "CID": "142200001",
    "TIME": 1767225600,
    "TXT": "Object Name\nAccess Gained by            \nJohn\nUser 1\nTel:+10000000123\n",
}
TEST_REPORT = {
    "CID": "160200000",
    "TXT": (
        "Object Name\nPeriodic Test\nSystem State: SLEEP Voltage:23.3V\n"
        "GSM Signal: 100% IMEI:864000000000000 HW:PROGATE FW:052502131936\n"
    ),
}


def test_parse_event_keeps_the_number_for_the_event_log() -> None:
    _, attrs = events.parse_event(CALL)
    assert attrs["subject_detail"] == "User 1 Tel:+10000000123"
    assert attrs["message"] == "Access Gained by John (User 1 Tel:+10000000123)"


def test_mask_event_hides_the_phone_number_in_every_field() -> None:
    _, attrs = events.parse_event(CALL)
    masked = events.mask_event(attrs)
    assert masked["subject_detail"] == "User 1 Tel:+********123"
    assert masked["message"] == "Access Gained by John (User 1 Tel:+********123)"
    assert masked["text"] == "Object Name\nAccess Gained by\nJohn\nUser 1\nTel:+********123"
    assert "10000000" not in str(masked)
    # Everything that is not a number stays as it was.
    assert masked["subject"] == "John"
    assert masked["user_or_zone"] == 1
    assert masked["cid"] == "142200001"
    assert masked["device_time"] == attrs["device_time"]
    assert attrs["subject_detail"] == "User 1 Tel:+10000000123"  # the original is not changed


def test_mask_event_hides_the_imei_and_keeps_the_firmware_version() -> None:
    _, attrs = events.parse_event(TEST_REPORT)
    masked = events.mask_event(attrs)
    assert "864000000000000" not in str(masked)
    assert "IMEI:************000" in masked["message"]
    assert "FW:052502131936" in masked["message"]
    assert "Voltage:23.3V" in masked["message"]
    assert "GSM Signal: 100%" in masked["message"]


def test_mask_numbers_forms() -> None:
    mask = events.mask_numbers
    assert mask("Tel:+10000000123") == "Tel:+********123"
    assert mask("000000123") == "******123"
    assert mask("John 000000123 (User 2)") == "John ******123 (User 2)"
    # Only the number is masked, not the digits that follow it.
    assert mask("Tel:+10000000123 2026-11-07 09:13") == "Tel:+********123 2026-11-07 09:13"
    assert mask("Zone 3 +10000000123 12 5") == "Zone 3 +********123 12 5"
    # Short numbers, dates and times are not phone numbers.
    assert mask("User 12") == "User 12"
    assert mask("Zone 3 alarm 2026-11-07 09:13:11") == "Zone 3 alarm 2026-11-07 09:13:11"
    assert mask("Voltage:23.3V") == "Voltage:23.3V"
    assert mask("") == ""


def test_masking_twice_changes_nothing() -> None:
    _, attrs = events.parse_event(CALL)
    once = events.mask_event(attrs)
    assert events.mask_event(once) == once
    assert events.mask_numbers("Tel:+********123") == "Tel:+********123"


def test_contact_id_message_is_not_masked() -> None:
    """An event without text reads "Contact ID <cid>": nine digits, not a number to hide."""
    _, attrs = events.parse_event({"CID": "160200000"})
    masked = events.mask_event(attrs)
    assert masked["message"] == "Contact ID 160200000"
    assert masked["cid"] == "160200000"
