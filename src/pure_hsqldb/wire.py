from __future__ import annotations

import socket
import struct
import datetime as _dt
import uuid as _uuid
from decimal import Decimal
from typing import Iterable

from .types import (
    BitString,
    HsqlType,
    IntervalMonth,
    IntervalSecond,
    LobRef,
    UnsupportedTypeError,
    convert_decimal,
    date_from_hsql_seconds,
    datetime_from_hsql,
    datetime_from_hsql_tz,
    time_from_seconds,
    time_from_seconds_tz,
)


class WireError(Exception):
    pass


def encode_hsql_utf(value: str | None) -> bytes:
    """Encode like org.hsqldb.lib.StringConverter.stringToUTFBytes.

    This is Java modified UTF / CESU-8 style over UTF-16 code units:
    U+0000 is encoded as C0 80 and supplementary code points are encoded as
    two 3-byte surrogate units, not as a single 4-byte UTF-8 sequence.
    """

    if not value:
        return b""
    units = value.encode("utf-16-be", "surrogatepass")
    out = bytearray()
    for i in range(0, len(units), 2):
        ch = (units[i] << 8) | units[i + 1]
        if 1 <= ch <= 0x7F:
            out.append(ch)
        elif ch <= 0x07FF:
            out.append(0xC0 | ((ch >> 6) & 0x1F))
            out.append(0x80 | (ch & 0x3F))
        else:
            out.append(0xE0 | ((ch >> 12) & 0x0F))
            out.append(0x80 | ((ch >> 6) & 0x3F))
            out.append(0x80 | (ch & 0x3F))
    return bytes(out)


def decode_hsql_utf(raw: bytes) -> str:
    """Decode HSQLDB modified UTF / CESU-8 strings."""

    units = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        # Java byte > 0 branch: only 1..127 are emitted as single bytes.
        if 1 <= b <= 0x7F:
            cp = b
            i += 1
        else:
            top = b >> 4
            if top in (0xC, 0xD):
                if i + 1 >= n:
                    raise WireError("truncated HSQLDB UTF sequence")
                b2 = raw[i + 1]
                if (b2 & 0xC0) != 0x80:
                    raise WireError("invalid HSQLDB UTF continuation byte")
                cp = ((b & 0x1F) << 6) | (b2 & 0x3F)
                i += 2
            elif top == 0xE:
                if i + 2 >= n:
                    raise WireError("truncated HSQLDB UTF sequence")
                b2, b3 = raw[i + 1], raw[i + 2]
                if (b2 & 0xC0) != 0x80 or (b3 & 0xC0) != 0x80:
                    raise WireError("invalid HSQLDB UTF continuation byte")
                cp = ((b & 0x0F) << 12) | ((b2 & 0x3F) << 6) | (b3 & 0x3F)
                i += 3
            else:
                raise WireError("invalid HSQLDB UTF leading byte")
        units += cp.to_bytes(2, "big")
    return units.decode("utf-16-be", "surrogatepass")


class HsqlBufferWriter:
    def __init__(self) -> None:
        self.buf = bytearray()

    def write_byte(self, value: int) -> None:
        self.buf.append(value & 0xff)

    def write_bool(self, value: bool) -> None:
        self.write_byte(1 if value else 0)

    def write_short(self, value: int) -> None:
        self.buf += struct.pack(">h", value)

    def write_type(self, value: int) -> None:
        self.write_short(value)

    def write_int(self, value: int) -> None:
        self.buf += struct.pack(">i", value)

    def write_long(self, value: int) -> None:
        self.buf += struct.pack(">q", value)

    def write_string(self, value: str | None) -> None:
        raw = encode_hsql_utf(value)
        self.write_int(len(raw))
        self.buf += raw

    def write_byte_array(self, value: bytes) -> None:
        self.write_int(len(value))
        self.buf += value

    def write_row_value(self, htype: HsqlType, value) -> None:
        if value is None:
            self.write_byte(0)
            return
        self.write_byte(1)
        self.write_typed_payload(htype, value)

    def write_typed_payload(self, htype: HsqlType, value) -> None:
        code = htype.code
        if htype.is_array:
            vals = list(value)
            elem = htype.element_type
            self.write_int(len(vals))
            for item in vals:
                self.write_row_value(elem, item)
            return
        if code in (-10, -9, -8, -1, 1, 12, 100, 137):
            self.write_string(str(value))
            return
        if code in (-6, 5):
            self.write_short(int(value))
            return
        if code == 4:
            self.write_int(int(value))
            return
        if code in (-5, 25):
            self.write_long(int(value))
            return
        if code in (6, 7, 8):
            self.write_long(struct.unpack(">q", struct.pack(">d", float(value)))[0])
            return
        if code in (2, 3):
            dec = Decimal(str(value))
            sign, digits, exp = dec.as_tuple()
            scale = -exp if exp < 0 else 0
            unscaled = int("".join(map(str, digits)) or "0")
            if sign:
                unscaled = -unscaled
            length = max(1, (unscaled.bit_length() + 8) // 8)
            self.write_byte_array(unscaled.to_bytes(length, "big", signed=True))
            self.write_int(scale)
            return
        if code == 16:
            self.write_bool(bool(value))
            return
        if code in (-4, -3, -2, 60, 61, 1111):
            self.write_byte_array(bytes(value))
            return
        if code == -11:
            raw = _uuid.UUID(str(value)).bytes if isinstance(value, str) else bytes(value)
            self.write_byte_array(raw)
            return
        if code in (14, 15):
            if isinstance(value, BitString):
                bit_length = value.bit_length
                raw = value.data
            elif isinstance(value, str):
                bit_length = len(value)
                raw = int(value or "0", 2).to_bytes((bit_length + 7) // 8, "big") if bit_length else b""
            else:
                raw = bytes(value)
                bit_length = len(raw) * 8
            self.write_int(bit_length)
            self.buf += raw[: (bit_length + 7) // 8]
            return
        if code == 91:
            if isinstance(value, _dt.datetime):
                d = value.date()
            elif isinstance(value, _dt.date):
                d = value
            else:
                d = _dt.date.fromisoformat(str(value))
            dt = _dt.datetime(d.year, d.month, d.day, tzinfo=_dt.timezone.utc)
            self.write_long(int(dt.timestamp()))
            return
        if code == 92:
            t = _coerce_time(value)
            self.write_int(t.hour * 3600 + t.minute * 60 + t.second)
            self.write_int(t.microsecond * 1000)
            return
        if code == 94:
            t = _coerce_time(value)
            offset = _offset_seconds(t.tzinfo, None)
            local_seconds = t.hour * 3600 + t.minute * 60 + t.second
            self.write_int((local_seconds - offset) % 86400)
            self.write_int(t.microsecond * 1000)
            self.write_int(offset)
            return
        if code == 93:
            value = _coerce_datetime(value)
            dt_utc = value.replace(tzinfo=_dt.timezone.utc) if value.tzinfo is None else value.astimezone(_dt.timezone.utc)
            self.write_long(int(dt_utc.timestamp()))
            self.write_int(value.microsecond * 1000)
            return
        if code == 95:
            value = _coerce_datetime(value)
            offset = _offset_seconds(value.tzinfo, value)
            dt_utc = value.replace(tzinfo=_dt.timezone.utc) if value.tzinfo is None else value.astimezone(_dt.timezone.utc)
            self.write_long(int(dt_utc.timestamp()))
            self.write_int(value.microsecond * 1000)
            self.write_int(offset)
            return
        if code in (101, 102, 107):
            months = value.months if isinstance(value, IntervalMonth) else int(value)
            self.write_long(months)
            return
        if code in (103, 104, 105, 106, 108, 109, 110, 111, 112, 113):
            if isinstance(value, IntervalSecond):
                seconds, nanos = value.seconds, value.nanos
            else:
                seconds, nanos = int(value), 0
            self.write_long(seconds)
            self.write_int(nanos)
            return
        raise UnsupportedTypeError(f"writing values for HSQLDB type {code} is not implemented")


class HsqlBufferReader:
    def __init__(self, data: bytes | bytearray, pos: int = 0) -> None:
        self.data = memoryview(data)
        self.pos = pos

    def remaining(self) -> int:
        return len(self.data) - self.pos

    def read(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise WireError(f"short buffer: need {n} bytes, have {self.remaining()}")
        out = self.data[self.pos:self.pos+n].tobytes()
        self.pos += n
        return out

    def read_byte(self) -> int:
        return struct.unpack(">b", self.read(1))[0]

    def read_ubyte(self) -> int:
        return self.read(1)[0]

    def read_bool(self) -> bool:
        return self.read_ubyte() != 0

    def read_short(self) -> int:
        return struct.unpack(">h", self.read(2))[0]

    def read_type(self) -> int:
        return self.read_short()

    def read_int(self) -> int:
        return struct.unpack(">i", self.read(4))[0]

    def read_long(self) -> int:
        return struct.unpack(">q", self.read(8))[0]

    def read_string(self) -> str:
        n = self.read_int()
        if n < 0:
            raise WireError("negative string length")
        if n == 0:
            return ""
        return decode_hsql_utf(self.read(n))

    def read_byte_array(self) -> bytes:
        n = self.read_int()
        if n < 0:
            raise WireError("negative byte array length")
        return self.read(n)

    def read_hsql_type_simple(self) -> HsqlType:
        code = self.read_type()
        if code == 50:
            base = self.read_type()
            return HsqlType(code=50, array_base_code=base)
        return HsqlType(code=code)

    def read_hsql_type(self) -> HsqlType:
        code = self.read_type()
        array_base = None
        if code == 50:
            array_base = self.read_type()
        precision = self.read_long()
        scale = self.read_int()
        return HsqlType(code=code, precision=precision, scale=scale, array_base_code=array_base)

    def read_row_value(self, htype: HsqlType):
        marker = self.read_ubyte()
        if marker == 0:
            return None
        code = htype.code
        if htype.is_array:
            n = self.read_int()
            elem = htype.element_type
            return tuple(self.read_row_value(elem) for _ in range(n))
        if code in (-10, -9, -8, -1, 1, 12, 100, 137):
            return self.read_string()
        if code in (-6, 5):
            return self.read_short()
        if code == 4:
            return self.read_int()
        if code in (-5, 25):
            return self.read_long()
        if code in (6, 7, 8):
            bits = self.read_long()
            return struct.unpack(">d", struct.pack(">Q", bits & 0xFFFFFFFFFFFFFFFF))[0]
        if code in (2, 3):
            raw = self.read_byte_array()
            scale = self.read_int()
            return convert_decimal(raw, scale)
        if code == 16:
            return self.read_bool()
        if code in (-4, -3, -2, 60, 61, -11):
            return self.read_byte_array()
        if code in (14, 15):
            bit_length = self.read_int()
            raw = self.read((bit_length + 7) // 8)
            return BitString(raw, bit_length)
        if code == 91:
            return date_from_hsql_seconds(self.read_long())
        if code == 92:
            return time_from_seconds(self.read_int(), self.read_int())
        if code == 94:
            return time_from_seconds_tz(self.read_int(), self.read_int(), self.read_int())
        if code == 93:
            return datetime_from_hsql(self.read_long(), self.read_int())
        if code == 95:
            return datetime_from_hsql_tz(self.read_long(), self.read_int(), self.read_int())
        if code in (101, 102, 107):
            return IntervalMonth(self.read_long())
        if code in (103, 104, 105, 106, 108, 109, 110, 111, 112, 113):
            return IntervalSecond(self.read_long(), self.read_int())
        if code == 30:
            return LobRef("BLOB", self.read_long())
        if code == 40:
            return LobRef("CLOB", self.read_long())
        if code == 1111:
            return self.read_byte_array()
        raise UnsupportedTypeError(f"reading HSQLDB type {code} is not implemented")


def _coerce_time(value) -> _dt.time:
    if isinstance(value, _dt.datetime):
        return value.timetz()
    if isinstance(value, _dt.time):
        return value
    return _dt.time.fromisoformat(str(value))


def _coerce_datetime(value) -> _dt.datetime:
    if isinstance(value, _dt.datetime):
        return value
    if isinstance(value, _dt.date):
        return _dt.datetime(value.year, value.month, value.day)
    return _dt.datetime.fromisoformat(str(value))


def _offset_seconds(tzinfo, value) -> int:
    if tzinfo is None:
        return 0
    offset = tzinfo.utcoffset(value)
    return int(offset.total_seconds()) if offset else 0


def recvall(sock: socket.socket, n: int) -> bytes:
    chunks: list[bytes] = []
    remaining = n
    while remaining:
        chunk = sock.recv(remaining)
        if not chunk:
            raise WireError("socket closed while reading")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)
