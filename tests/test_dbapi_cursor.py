from __future__ import annotations

from pure_hsqldb.dbapi import Cursor


def test_fetchmany_zero_does_not_advance(fake_connection) -> None:
    cursor = Cursor(fake_connection)
    cursor._rows = [(1,), (2,)]

    assert cursor.fetchmany(0) == []
    assert cursor.fetchone() == (1,)


class _FakeConnection:
    def _check(self) -> None:
        return None


def pytest_generate_tests(metafunc):
    if "fake_connection" in metafunc.fixturenames:
        metafunc.parametrize("fake_connection", [_FakeConnection()])
