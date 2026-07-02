from __future__ import annotations

from typing import Any, Sequence

from .client import HSQLDB, HSQLDBError, QueryResult

apilevel = "2.0"
threadsafety = 1
paramstyle = "qmark"


class Error(Exception):
    pass


class DatabaseError(Error):
    pass


class OperationalError(DatabaseError):
    pass


class ProgrammingError(DatabaseError):
    pass


class Connection:
    def __init__(self, inner: HSQLDB) -> None:
        self.inner = inner.connect()
        self.closed = False

    def cursor(self) -> "Cursor":
        self._check()
        return Cursor(self)

    def commit(self) -> None:
        self._check()
        self.inner.commit()

    def rollback(self) -> None:
        self._check()
        self.inner.rollback()

    def close(self) -> None:
        if not self.closed:
            self.inner.close()
            self.closed = True

    def __enter__(self) -> "Connection":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _check(self) -> None:
        if self.closed:
            raise ProgrammingError("connection is closed")


class Cursor:
    arraysize = 1

    def __init__(self, connection: Connection) -> None:
        self.connection = connection
        self._rows: list[tuple[Any, ...]] = []
        self._pos = 0
        self.description = None
        self.rowcount = -1
        self.last_result: QueryResult | None = None
        self.closed = False

    def execute(self, operation: str, parameters: Sequence[Any] | None = None) -> "Cursor":
        self._check()
        try:
            result = self.connection.inner.execute(operation, parameters)
        except HSQLDBError as exc:
            raise DatabaseError(str(exc)) from exc
        self.last_result = result
        self._rows = result.rows
        self._pos = 0
        self.rowcount = len(result.rows) if result.rows else result.update_count
        if result.columns:
            types = result.raw.metadata.column_types if result.raw and result.raw.metadata else []
            self.description = [
                (name, types[i].code if i < len(types) else None, None, None, None, None, None)
                for i, name in enumerate(result.columns)
            ]
        else:
            self.description = None
        return self

    def executemany(self, operation: str, seq_of_parameters: Sequence[Sequence[Any]]) -> "Cursor":
        self._check()
        total = 0
        last_result: QueryResult | None = None
        try:
            with self.connection.inner.prepare(operation) as statement:
                for parameters in seq_of_parameters:
                    last_result = statement.execute(parameters)
                    if last_result.update_count >= 0:
                        total += last_result.update_count
        except HSQLDBError as exc:
            raise DatabaseError(str(exc)) from exc
        self.last_result = last_result
        self._rows = []
        self._pos = 0
        self.description = None
        self.rowcount = total
        return self

    def fetchone(self):
        self._check()
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchmany(self, size: int | None = None):
        self._check()
        limit = self.arraysize if size is None else size
        rows = self._rows[self._pos : self._pos + limit]
        self._pos += len(rows)
        return rows

    def fetchall(self):
        self._check()
        rows = self._rows[self._pos :]
        self._pos = len(self._rows)
        return rows

    def close(self) -> None:
        self.closed = True

    def __iter__(self):
        return self

    def __next__(self):
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row

    def _check(self) -> None:
        self.connection._check()
        if self.closed:
            raise ProgrammingError("cursor is closed")


def connect(
    *,
    host: str = "127.0.0.1",
    port: int = 9001,
    database: str = "",
    user: str = "",
    password: str = "",
    url: str | None = None,
    timeout: float | None = 10.0,
) -> Connection:
    if url:
        inner = HSQLDB.from_url(url, user=user, password=password, timeout=timeout)
    else:
        inner = HSQLDB(host=host, port=port, database=database, user=user, password=password, timeout=timeout)
    return Connection(inner)
