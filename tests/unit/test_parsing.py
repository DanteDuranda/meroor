from datetime import UTC, datetime
from decimal import Decimal

import pytest

from meroor.parsing import MAX_ERRORS, parse_readings

NOW = datetime(2026, 12, 1, tzinfo=UTC)
HEADER = "meter_id,timestamp,value\n"


def codes(text: str | bytes) -> list[tuple[int, str]]:
    raw = text if isinstance(text, bytes) else text.encode()
    return [(error.line, error.code) for error in parse_readings(raw, NOW).errors]


def test_valid_file() -> None:
    result = parse_readings(f"{HEADER}HU-001,2026-11-01T00:00:00+01:00,12.5\n".encode(), NOW)
    assert result.errors == []
    reading = result.readings[0]
    assert reading.meter_id == "HU-001"
    assert reading.taken_at == datetime(2026, 10, 31, 23, tzinfo=UTC)
    assert reading.value == Decimal("12.500")


def test_hungarian_excel_export_with_bom_semicolon_and_decimal_comma() -> None:
    raw = "﻿meter_id;timestamp;value\r\nHU-001;2026-11-01T00:00:00+01:00;1234,5\r\n".encode()
    result = parse_readings(raw, NOW)
    assert result.errors == []
    assert result.readings[0].value == Decimal("1234.500")


@pytest.mark.parametrize(
    ("row", "code"),
    [
        ("HU-001,2026-11-01T00:00:00+01:00", "columns"),
        ("hu 001,2026-11-01T00:00:00+01:00,1", "meter_id"),
        ("HU-001,tegnap,1", "timestamp"),
        ("HU-001,2026-11-01T00:00:00,1", "timezone"),
        ("HU-001,2027-01-01T00:00:00+01:00,1", "future"),
        ("HU-001,2026-11-01T00:00:00+01:00,sok", "value"),
        ("HU-001,2026-11-01T00:00:00+01:00,-1", "value"),
        ("HU-001,2026-11-01T00:00:00+01:00,NaN", "value"),
        ("HU-001,2026-11-01T00:00:00+01:00,1e30", "value"),
    ],
)
def test_invalid_row_is_reported_with_its_line(row: str, code: str) -> None:
    good = "HU-001,2026-10-01T00:00:00+02:00,1\n"
    assert codes(HEADER + good + row + "\n") == [(3, code)]


def test_every_error_is_collected() -> None:
    assert codes(HEADER + "x\nHU-001,rossz,1\n\nHU-001,2026-11-01T00:00:00+01:00,x\n") == [
        (2, "columns"),
        (3, "timestamp"),
        (5, "value"),
    ]


def test_same_instant_in_another_zone_is_duplicate() -> None:
    rows = "HU-001,2026-11-01T01:00:00+01:00,1\nHU-001,2026-11-01T00:00:00+00:00,2\n"
    assert codes(HEADER + rows) == [(3, "duplicate")]


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"\xff\xfe\x00", "encoding"),
        (b"meter_id,timestamp,value\nA\x00,b,c\n", "encoding"),
        (b"a,b,c\n", "header"),
        (b"", "header"),
        (HEADER.encode(), "empty"),
    ],
)
def test_unusable_file(raw: bytes, code: str) -> None:
    assert [c for _, c in codes(raw)] == [code]


def test_error_count_is_bounded() -> None:
    result = codes(HEADER + "x\n" * (MAX_ERRORS + 50))
    assert len(result) == MAX_ERRORS + 1
    assert result[-1][1] == "too_many_errors"
