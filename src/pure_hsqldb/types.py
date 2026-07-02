from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterable
import datetime as _dt
import struct


@dataclass(frozen=True)
class HsqlType:
    code: int
    precision: int = 0
    scale: int = 0
    array_base_code: int | None = None

    @property
    def is_array(self) -> bool:
        return self.code == 50 and self.array_base_code is not None

    @property
    def element_type(self) -> "HsqlType":
        if not self.is_array:
            raise TypeError("not an ARRAY type")
        return HsqlType(code=int(self.array_base_code or 0))


@dataclass(frozen=True)
class BitString:
    """HSQLDB BIT / BIT VARYING value.

    HSQLDB encodes these as bit length + raw bytes. Keeping the bit length is
    necessary because the final byte can contain padding bits.
    """

    data: bytes
    bit_length: int

    def to01(self) -> str:
        bits = "".join(f"{b:08b}" for b in self.data)
        return bits[: self.bit_length]

    def __str__(self) -> str:
        return self.to01()

    def __repr__(self) -> str:
        return f"BitString({self.to01()!r})"


@dataclass(frozen=True)
class LobRef:
    kind: str
    id: int

    def __repr__(self) -> str:
        return f"LobRef(kind={self.kind!r}, id={self.id})"


@dataclass(frozen=True)
class IntervalMonth:
    months: int

    def __repr__(self) -> str:
        return f"IntervalMonth(months={self.months})"


@dataclass(frozen=True)
class IntervalSecond:
    seconds: int
    nanos: int = 0

    def __repr__(self) -> str:
        return f"IntervalSecond(seconds={self.seconds}, nanos={self.nanos})"


TYPE_NAMES = {
    -11: "UUID",
    -6: "TINYINT",
    0: "NULL",
    1: "CHAR",
    2: "NUMERIC",
    3: "DECIMAL",
    4: "INTEGER",
    5: "SMALLINT",
    6: "FLOAT",
    7: "REAL",
    8: "DOUBLE",
    12: "VARCHAR",
    14: "BIT",
    15: "BIT VARYING",
    16: "BOOLEAN",
    25: "BIGINT",
    30: "BLOB",
    40: "CLOB",
    50: "ARRAY",
    60: "BINARY",
    61: "VARBINARY",
    91: "DATE",
    92: "TIME",
    93: "TIMESTAMP",
    94: "TIME WITH TIME ZONE",
    95: "TIMESTAMP WITH TIME ZONE",
    101: "INTERVAL YEAR",
    102: "INTERVAL MONTH",
    103: "INTERVAL DAY",
    104: "INTERVAL HOUR",
    105: "INTERVAL MINUTE",
    106: "INTERVAL SECOND",
    107: "INTERVAL YEAR TO MONTH",
    108: "INTERVAL DAY TO HOUR",
    109: "INTERVAL DAY TO MINUTE",
    110: "INTERVAL DAY TO SECOND",
    111: "INTERVAL HOUR TO MINUTE",
    112: "INTERVAL HOUR TO SECOND",
    113: "INTERVAL MINUTE TO SECOND",
    1111: "OTHER",
}


def type_name(code: int) -> str:
    return TYPE_NAMES.get(code, f"TYPE_{code}")


def convert_decimal(unscaled: bytes, scale: int) -> Decimal:
    n = int.from_bytes(unscaled, "big", signed=True)
    if scale:
        return Decimal(n).scaleb(-scale)
    return Decimal(n)


def date_from_hsql_seconds(seconds: int) -> _dt.date:
    return _dt.datetime.fromtimestamp(seconds, tz=_dt.timezone.utc).date()


def time_from_seconds(seconds: int, nanos: int = 0) -> _dt.time:
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return _dt.time(hours % 24, minutes, secs, nanos // 1000)


def time_from_seconds_tz(seconds: int, nanos: int = 0, zone_seconds: int = 0) -> _dt.time:
    # HSQLDB TimeData for TIME WITH TIME ZONE stores seconds normalized to UTC
    # plus the original zone offset. Present the local wall-clock time with
    # tzinfo, matching JDBC OffsetTime display.
    tz = _dt.timezone(_dt.timedelta(seconds=zone_seconds))
    t = time_from_seconds((seconds + zone_seconds) % 86400, nanos)
    return t.replace(tzinfo=tz)


def datetime_from_hsql(seconds: int, nanos: int = 0) -> _dt.datetime:
    return _dt.datetime.fromtimestamp(seconds, tz=_dt.timezone.utc).replace(microsecond=nanos // 1000).replace(tzinfo=None)


def datetime_from_hsql_tz(seconds: int, nanos: int = 0, zone_seconds: int = 0) -> _dt.datetime:
    tz = _dt.timezone(_dt.timedelta(seconds=zone_seconds))
    return _dt.datetime.fromtimestamp(seconds, tz=_dt.timezone.utc).replace(microsecond=nanos // 1000).astimezone(tz)


class UnsupportedTypeError(NotImplementedError):
    pass
