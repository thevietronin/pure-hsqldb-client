from __future__ import annotations

import socket
import struct
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Sequence
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import constants as C
from .result import (
    HsqlResult,
    ResultMetaData,
    build_close_result,
    build_connect,
    build_endtran,
    build_execute_direct,
    build_execute_prepared,
    build_free_statement,
    build_prepare,
    build_request_data,
    build_simple_mode,
    parse_result_frame,
)
from .wire import WireError, recvall


class HSQLDBError(Exception):
    def __init__(self, message: str, code: int = 0, state: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.state = state


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    update_count: int = 0
    raw: HsqlResult | None = None

    def dicts(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row)) for row in self.rows]


@dataclass
class PreparedStatement:
    connection: "HSQLDB"
    statement_id: int
    result_metadata: ResultMetaData | None
    parameter_metadata: ResultMetaData
    closed: bool = False

    def execute(self, parameters: Sequence[Any] | None = None, *, fetch_size: int = 0, max_rows: int = 0) -> QueryResult:
        if self.closed:
            raise HSQLDBError("prepared statement is closed")
        return self.connection.execute_prepared(self, parameters or (), fetch_size=fetch_size, max_rows=max_rows)

    def close(self) -> None:
        if not self.closed:
            self.connection.close_statement(self)
            self.closed = True

    def __enter__(self) -> "PreparedStatement":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class HSQLDB:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 9001,
        database: str = "",
        user: str = "",
        password: str = "",
        timeout: float | None = 10.0,
        timezone: str = "UTC",
    ) -> None:
        self.host = host
        self.port = int(port)
        self.database = database
        self.user = user
        self.password = password
        self.timeout = timeout
        self.timezone = timezone
        self.sock: socket.socket | None = None
        self.session_id = 0
        self.database_id = 0
        self.database_name = ""
        self.server_properties = ""
        self.random_id = 0

    @classmethod
    def from_url(cls, url: str, user: str = "", password: str = "", **kwargs) -> "HSQLDB":
        jdbc_prefix = "jdbc:hsqldb:"
        if url.startswith(jdbc_prefix):
            wire_url = url[len(jdbc_prefix) :]
        else:
            wire_url = url
        if not wire_url.startswith("hsql://"):
            raise ValueError("only hsql:// URLs are supported")
        location, _, _properties = wire_url.partition(";")
        parsed = urlsplit(location)
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("credentials in HSQLDB URLs are not supported; pass user and password separately")
        if not parsed.hostname:
            raise ValueError("HSQLDB URL must include a host")
        host = parsed.hostname
        port = parsed.port or 9001
        database = parsed.path.lstrip("/").lower()
        return cls(host=host, port=port, database=database, user=user, password=password, **kwargs)

    def __repr__(self) -> str:
        password = "<redacted>" if self.password else "<empty>"
        return (
            f"HSQLDB(host={self.host!r}, port={self.port!r}, database={self.database!r}, "
            f"user={self.user!r}, password={password}, timeout={self.timeout!r}, timezone={self.timezone!r})"
        )

    def __enter__(self) -> "HSQLDB":
        return self.connect()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def connect(self) -> "HSQLDB":
        if self.sock is not None:
            return self
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._send_raw(struct.pack(">i", C.HANDSHAKE_INT))
        result = self._request(build_connect(self.user, self.password, self.database, self.timezone, self._tz_offset_seconds()))
        self._raise_if_error(result)
        if result.mode != C.CONNECTACKNOWLEDGE:
            raise HSQLDBError(f"unexpected connect response mode {result.mode}")
        self.session_id = result.session_id
        self.database_id = result.database_id
        self.database_name = result.database_name
        self.server_properties = result.main_string
        self.random_id = result.random_id
        return self

    def close(self) -> None:
        sock = self.sock
        if sock is None:
            return
        try:
            self._request(build_simple_mode(C.DISCONNECT))
        except Exception:
            pass
        try:
            sock.close()
        finally:
            self.sock = None

    def execute(self, sql: str, parameters: Sequence[Any] | None = None, *, fetch_size: int = 0, max_rows: int = 0) -> QueryResult:
        if parameters:
            with self.prepare(sql) as statement:
                return statement.execute(parameters, fetch_size=fetch_size, max_rows=max_rows)
        if self.sock is None:
            self.connect()
        result = self._request(build_execute_direct(sql, max_rows=max_rows, fetch_size=fetch_size))
        return self._query_result(result)

    def prepare(self, sql: str) -> PreparedStatement:
        if self.sock is None:
            self.connect()
        result = self._request(build_prepare(sql))
        self._raise_if_error(result)
        if result.mode != C.PREPARE_ACK or result.parameter_metadata is None:
            raise HSQLDBError(f"unexpected prepare response mode {result.mode}")
        return PreparedStatement(
            connection=self,
            statement_id=result.statement_id,
            result_metadata=result.metadata,
            parameter_metadata=result.parameter_metadata,
        )

    def execute_prepared(self, statement: PreparedStatement, parameters: Sequence[Any] | None = None, *, fetch_size: int = 0, max_rows: int = 0) -> QueryResult:
        if self.sock is None:
            self.connect()
        result = self._request(
            build_execute_prepared(
                statement.statement_id,
                statement.parameter_metadata,
                list(parameters or ()),
                max_rows=max_rows,
                fetch_size=fetch_size,
            )
        )
        return self._query_result(result)

    def close_statement(self, statement: PreparedStatement | int) -> None:
        statement_id = statement if isinstance(statement, int) else statement.statement_id
        if self.sock is None:
            return
        result = self._request(build_free_statement(int(statement_id)))
        self._raise_if_error(result)

    def close_result(self, result_id: int) -> None:
        if self.sock is None or not result_id:
            return
        result = self._request(build_close_result(result_id))
        self._raise_if_error(result)

    def fetchall(self, sql: str, parameters: Sequence[Any] | None = None) -> list[tuple[Any, ...]]:
        return self.execute(sql, parameters).rows

    def fetchdicts(self, sql: str, parameters: Sequence[Any] | None = None) -> list[dict[str, Any]]:
        return self.execute(sql, parameters).dicts()

    def scalar(self, sql: str, parameters: Sequence[Any] | None = None) -> Any:
        rows = self.fetchall(sql, parameters)
        return rows[0][0] if rows and rows[0] else None

    def commit(self) -> None:
        result = self._request(build_endtran(C.TX_COMMIT))
        self._raise_if_error(result)

    def rollback(self) -> None:
        result = self._request(build_endtran(C.TX_ROLLBACK))
        self._raise_if_error(result)

    def set_autocommit(self, enabled: bool) -> None:
        self.execute(f"SET AUTOCOMMIT {'TRUE' if enabled else 'FALSE'}")

    def _query_result(self, result: HsqlResult) -> QueryResult:
        self._raise_if_error(result)
        if result.is_data:
            self._fetch_remaining_rows(result)
            return QueryResult(columns=result.labels, rows=result.rows, update_count=result.update_count, raw=result)
        return QueryResult(columns=[], rows=[], update_count=result.update_count, raw=result)

    def _fetch_remaining_rows(self, result: HsqlResult) -> None:
        if not result.is_data:
            return
        total = result.total_size or result.update_count
        nav_id = result.nav_id or result.result_id
        if nav_id and total > len(result.rows):
            while len(result.rows) < total:
                want = result.fetch_size or min(256, total - len(result.rows))
                block = self._request(build_request_data(nav_id, len(result.rows), want))
                self._raise_if_error(block)
                if block.metadata is None:
                    block.metadata = result.metadata
                if not block.rows:
                    break
                result.rows.extend(block.rows)
            result.block_size = len(result.rows)

    def _tz_offset_seconds(self) -> int:
        try:
            zone = ZoneInfo(self.timezone)
            offset = datetime.now(zone).utcoffset()
            return int(offset.total_seconds()) if offset else 0
        except Exception:
            return 0

    def _send_raw(self, data: bytes) -> None:
        if self.sock is None:
            raise HSQLDBError("not connected")
        self.sock.sendall(data)

    def _request(self, frame: bytes) -> HsqlResult:
        self._send_raw(frame)
        return self._read_result_chain()

    def _read_result_chain(self) -> HsqlResult:
        if self.sock is None:
            raise HSQLDBError("not connected")
        mode = recvall(self.sock, 1)[0]
        size_raw = recvall(self.sock, 4)
        size = int.from_bytes(size_raw, "big", signed=True)
        if size < 4:
            raise WireError(f"invalid result size {size}")
        body = recvall(self.sock, size - 4)
        result = parse_result_frame(mode, size_raw + body)
        while True:
            next_mode = recvall(self.sock, 1)[0]
            if next_mode == 0:
                break
            size_raw = recvall(self.sock, 4)
            size = int.from_bytes(size_raw, "big", signed=True)
            if size < 4:
                raise WireError(f"invalid chained result size {size}")
            body = recvall(self.sock, size - 4)
            result.chained.append(parse_result_frame(next_mode, size_raw + body))
        return result

    def _raise_if_error(self, result: HsqlResult) -> None:
        if result.is_error:
            message = result.main_string or "HSQLDB error"
            if result.sub_string:
                message = f"{message} [{result.sub_string}]"
            raise HSQLDBError(message, code=result.error_code, state=result.sub_string)
