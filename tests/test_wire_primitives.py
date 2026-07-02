from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from pure_hsqldb.types import BitString, HsqlType, IntervalMonth, IntervalSecond
from pure_hsqldb.wire import HsqlBufferReader, HsqlBufferWriter, WireError, decode_hsql_utf


@pytest.mark.parametrize(
    ("htype", "value", "expected"),
    [
        (HsqlType(16), True, True),
        (HsqlType(-6), -7, -7),
        (HsqlType(5), 32000, 32000),
        (HsqlType(4), 123456, 123456),
        (HsqlType(25), 2**40, 2**40),
        (HsqlType(8), 1.5, 1.5),
        (HsqlType(3), Decimal("123.45"), Decimal("123.45")),
        (HsqlType(12), "Tiếng Việt", "Tiếng Việt"),
        (HsqlType(61), b"\x00\x01\xff", b"\x00\x01\xff"),
        (HsqlType(14), BitString(b"\xa0", 4), BitString(b"\xa0", 4)),
        (HsqlType(91), dt.date(2026, 7, 3), dt.date(2026, 7, 3)),
        (HsqlType(92), dt.time(1, 2, 3, 456789), dt.time(1, 2, 3, 456789)),
        (HsqlType(93), dt.datetime(2026, 7, 3, 1, 2, 3, 456789), dt.datetime(2026, 7, 3, 1, 2, 3, 456789)),
        (HsqlType(107), IntervalMonth(14), IntervalMonth(14)),
        (HsqlType(110), IntervalSecond(93784, 123), IntervalSecond(93784, 123)),
        (HsqlType(50, array_base_code=4), (1, None, 3), (1, None, 3)),
    ],
)
def test_row_value_roundtrip(htype: HsqlType, value, expected) -> None:
    writer = HsqlBufferWriter()
    writer.write_row_value(htype, value)

    assert HsqlBufferReader(writer.buf).read_row_value(htype) == expected


def test_null_row_value_roundtrip() -> None:
    writer = HsqlBufferWriter()
    writer.write_row_value(HsqlType(4), None)

    assert HsqlBufferReader(writer.buf).read_row_value(HsqlType(4)) is None


@pytest.mark.parametrize("payload", [b"\xc0", b"\xe0\x80", b"\x80", b"\xf0\x80\x80\x80"])
def test_modified_utf_rejects_invalid_or_truncated_payload(payload: bytes) -> None:
    with pytest.raises(WireError):
        decode_hsql_utf(payload)

