from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import constants as C
from .types import HsqlType, type_name
from .wire import HsqlBufferReader, HsqlBufferWriter, WireError


@dataclass
class Column:
    label: str
    type: HsqlType
    catalog: str = ""
    schema: str = ""
    table: str = ""
    name: str = ""
    attrs: int = 0


@dataclass
class ResultMetaData:
    type: int
    column_count: int
    extended_column_count: int
    column_types: list[HsqlType] = field(default_factory=list)
    column_labels: list[str] = field(default_factory=list)
    columns: list[Column] = field(default_factory=list)
    col_indexes: list[int] = field(default_factory=list)

    @property
    def labels(self) -> list[str]:
        if self.column_labels:
            return self.column_labels[:self.column_count]
        if self.columns:
            return [(c.label or c.name) for c in self.columns[:self.column_count]]
        return [f"COL{i+1}" for i in range(self.column_count)]

    @property
    def type_names(self) -> list[str]:
        return [type_name(t.code) for t in self.column_types[:self.column_count]]


def read_metadata(r: HsqlBufferReader) -> ResultMetaData:
    meta_type = r.read_int()
    column_count = r.read_int()
    md = ResultMetaData(type=meta_type, column_count=column_count, extended_column_count=column_count)

    if meta_type in (C.SIMPLE_RESULT_METADATA, C.UPDATE_RESULT_METADATA):
        md.column_types = [r.read_hsql_type_simple() for _ in range(column_count)]
        return md

    if meta_type == C.GENERATED_INDEX_METADATA:
        md.col_indexes = [r.read_int() for _ in range(column_count)]
        return md

    if meta_type == C.GENERATED_NAME_METADATA:
        md.column_labels = [r.read_string() for _ in range(column_count)]
        return md

    if meta_type == C.PARAM_METADATA_TYPE:
        md.column_types = []
        md.column_labels = []
        for _ in range(column_count):
            md.column_types.append(r.read_hsql_type())
            md.column_labels.append(r.read_string())
            _attrs = r.read_ubyte()
        return md

    if meta_type == C.RESULT_METADATA:
        extended = r.read_int()
        md.extended_column_count = extended
        md.column_types = [r.read_hsql_type() for _ in range(extended)]
        md.column_labels = []
        md.columns = []
        for i in range(column_count):
            label = r.read_string()
            catalog = r.read_string()
            schema = r.read_string()
            table = r.read_string()
            name = r.read_string()
            attrs = r.read_ubyte()
            md.column_labels.append(label)
            md.columns.append(Column(label, md.column_types[i], catalog, schema, table, name, attrs))
        if column_count != extended:
            md.col_indexes = [r.read_int() for _ in range(column_count)]
        return md

    raise WireError(f"unsupported ResultMetaData type {meta_type}")


@dataclass
class HsqlResult:
    mode: int
    update_count: int = 0
    fetch_size: int = 0
    result_id: int = 0
    statement_id: int = 0
    statement_return_type: int = 0
    rs_properties: int = 0
    query_timeout: int = 0
    database_id: int = 0
    session_id: int = 0
    database_name: str = ""
    main_string: str = ""
    sub_string: str = ""
    zone_string: str = ""
    error_code: int = 0
    random_id: int = 0
    nav_id: int = 0
    total_size: int = 0
    offset: int = 0
    block_size: int = 0
    metadata: ResultMetaData | None = None
    parameter_metadata: ResultMetaData | None = None
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    chained: list["HsqlResult"] = field(default_factory=list)

    @property
    def is_error(self) -> bool:
        return self.mode == C.ERROR

    @property
    def is_data(self) -> bool:
        return self.mode in (C.DATA, C.DATAHEAD, C.DATAROWS, C.GENERATED)

    @property
    def labels(self) -> list[str]:
        return self.metadata.labels if self.metadata else []


def _read_nav(r: HsqlBufferReader, metadata: ResultMetaData, block_style: bool) -> tuple[int, int, int, list[tuple[Any, ...]]]:
    if block_style:
        nav_id = r.read_long()
        total_size = r.read_int()
        offset = r.read_int()
        block_size = r.read_int()
        nrows = block_size
    else:
        nav_id = 0
        total_size = r.read_int()
        offset = 0
        nrows = total_size
    types = metadata.column_types[: metadata.extended_column_count]
    rows = []
    for _ in range(nrows):
        row = tuple(r.read_row_value(t) for t in types)
        rows.append(row[: metadata.column_count])
    return nav_id, total_size, offset, rows


def parse_result_frame(mode: int, payload: bytes) -> HsqlResult:
    # Payload here includes the 4-byte size header at offset 0, just like RowInputBinary.
    r = HsqlBufferReader(payload, pos=4)
    out = HsqlResult(mode=mode)

    if mode in (C.DISCONNECT, C.RESETSESSION, C.STARTTRAN, C.PREPARECOMMIT):
        return out

    if mode == C.UPDATECOUNT:
        out.update_count = r.read_int()
        return out

    if mode in (C.ERROR, C.WARNING):
        out.main_string = r.read_string()
        out.sub_string = r.read_string()
        out.error_code = r.read_int()
        return out

    if mode == C.CONNECTACKNOWLEDGE:
        out.database_id = r.read_int()
        out.session_id = r.read_long()
        out.database_name = r.read_string()
        out.main_string = r.read_string()
        out.random_id = r.read_int()
        return out

    if mode == C.CONNECT:
        out.database_name = r.read_string()
        out.main_string = r.read_string()
        out.sub_string = r.read_string()
        out.zone_string = r.read_string()
        out.update_count = r.read_int()
        return out

    if mode == C.EXECDIRECT:
        out.update_count = r.read_int()
        out.fetch_size = r.read_int()
        out.statement_return_type = r.read_byte()
        out.main_string = r.read_string()
        out.rs_properties = r.read_byte()
        out.query_timeout = r.read_short()
        out.random_id = r.read_byte()  # generateKeys field reused
        return out

    if mode == C.PREPARE_ACK:
        out.statement_return_type = r.read_byte()
        out.statement_id = r.read_long()
        out.rs_properties = r.read_byte()
        out.metadata = read_metadata(r)
        out.parameter_metadata = read_metadata(r)
        return out

    if mode in (C.DATA, C.DATAHEAD, C.GENERATED):
        out.result_id = r.read_long()
        out.update_count = r.read_int()
        out.fetch_size = r.read_int()
        out.rs_properties = r.read_byte()
        out.metadata = read_metadata(r)
        nav_id, total_size, offset, rows = _read_nav(r, out.metadata, block_style=True)
        out.nav_id = nav_id
        out.total_size = total_size
        out.offset = offset
        out.block_size = len(rows)
        out.rows = rows
        return out

    if mode == C.DATAROWS:
        out.metadata = read_metadata(r)
        nav_id, total_size, offset, rows = _read_nav(r, out.metadata, block_style=True)
        out.nav_id = nav_id
        out.total_size = total_size
        out.offset = offset
        out.block_size = len(rows)
        out.rows = rows
        return out

    if mode in (C.BATCHEXECDIRECT, C.BATCHEXECUTE, C.BATCHEXECRESPONSE):
        out.update_count = r.read_int()
        out.fetch_size = r.read_int()
        out.statement_id = r.read_long()
        out.query_timeout = r.read_short()
        out.metadata = read_metadata(r)
        nav_id, total_size, offset, rows = _read_nav(r, out.metadata, block_style=False)
        out.nav_id = nav_id
        out.total_size = total_size
        out.offset = offset
        out.block_size = len(rows)
        out.rows = rows
        return out

    if mode == C.REQUESTDATA:
        out.result_id = r.read_long()
        out.update_count = r.read_int()
        out.fetch_size = r.read_int()
        return out

    if mode == C.CLOSE_RESULT:
        out.result_id = r.read_long()
        return out

    # Unknown but non-fatal. Leave payload uninterpreted.
    return out


def build_frame(mode: int, writer: HsqlBufferWriter) -> bytes:
    # The int after mode is RowOutputBinary's "size" value: 4 + body length.
    size = 4 + len(writer.buf)
    return bytes([mode & 0xff]) + size.to_bytes(4, "big", signed=True) + bytes(writer.buf) + b"\x00"


def build_connect(user: str, password: str, database: str, zone: str, offset_seconds: int) -> bytes:
    w = HsqlBufferWriter()
    w.write_string(database)
    w.write_string(user)
    w.write_string(password)
    w.write_string(zone)
    w.write_int(offset_seconds)
    return build_frame(C.CONNECT, w)


def build_execute_direct(sql: str, *, max_rows: int = 0, fetch_size: int = 0, rs_properties: int = 0, query_timeout: int = 0, generate_keys: int = C.RETURN_NO_GENERATED_KEYS) -> bytes:
    w = HsqlBufferWriter()
    w.write_int(max_rows)
    w.write_int(fetch_size)
    w.write_byte(0)  # statementReturnType: let server infer
    w.write_string(sql)
    w.write_byte(rs_properties)
    w.write_short(query_timeout)
    w.write_byte(generate_keys)
    return build_frame(C.EXECDIRECT, w)


def build_prepare(sql: str, *, statement_return_type: int = 0, rs_properties: int = 0, generate_keys: int = C.RETURN_NO_GENERATED_KEYS) -> bytes:
    w = HsqlBufferWriter()
    w.write_byte(statement_return_type)
    w.write_string(sql)
    w.write_byte(rs_properties)
    w.write_byte(generate_keys)
    return build_frame(C.PREPARE, w)


def build_execute_prepared(statement_id: int, metadata: ResultMetaData, values: list[Any], *, max_rows: int = 0, fetch_size: int = 0, rs_properties: int = 0, query_timeout: int = 0) -> bytes:
    if len(values) != metadata.column_count:
        raise ValueError("parameter count does not match prepared-statement metadata")
    w = HsqlBufferWriter()
    w.write_int(max_rows)
    w.write_int(fetch_size)
    w.write_long(statement_id)
    w.write_byte(rs_properties)
    w.write_short(query_timeout)
    w.write_int(1)
    for htype, value in zip(metadata.column_types[:metadata.column_count], values):
        w.write_row_value(htype, value)
    return build_frame(C.EXECUTE, w)


def build_free_statement(statement_id: int) -> bytes:
    w = HsqlBufferWriter()
    w.write_long(statement_id)
    return build_frame(C.FREESTMT, w)


def build_close_result(result_id: int) -> bytes:
    w = HsqlBufferWriter()
    w.write_long(result_id)
    return build_frame(C.CLOSE_RESULT, w)


def build_simple_mode(mode: int) -> bytes:
    w = HsqlBufferWriter()
    return build_frame(mode, w)


def build_endtran(action: int) -> bytes:
    w = HsqlBufferWriter()
    w.write_int(action)
    return build_frame(C.ENDTRAN, w)

def build_request_data(result_id: int, offset: int, fetch_size: int) -> bytes:
    w = HsqlBufferWriter()
    w.write_long(result_id)
    w.write_int(offset)
    w.write_int(fetch_size)
    return build_frame(C.REQUESTDATA, w)
