from __future__ import annotations

import os
import uuid

import pytest

from pure_hsqldb import HSQLDB

pytestmark = pytest.mark.external


@pytest.fixture()
def external_db():
    if os.environ.get("HSQLDB_EXTERNAL_WRITE_TESTS") != "1":
        pytest.skip("set HSQLDB_EXTERNAL_WRITE_TESTS=1 to run external write tests")
    url = os.environ.get("HSQLDB_EXTERNAL_URL")
    user = os.environ.get("HSQLDB_EXTERNAL_USER")
    if not url or user is None:
        pytest.skip("set HSQLDB_EXTERNAL_URL and HSQLDB_EXTERNAL_USER")
    with HSQLDB.from_url(
        url,
        user=user,
        password=os.environ.get("HSQLDB_EXTERNAL_PASSWORD", ""),
        timeout=float(os.environ.get("HSQLDB_EXTERNAL_TIMEOUT", "10")),
    ) as conn:
        yield conn


def test_external_scalar_prepared_routine_and_cleanup(external_db):
    suffix = uuid.uuid4().hex[:8].upper()
    table = f"PY_HSQLDB_EXT_LOG_{suffix}"
    function = f"PY_HSQLDB_EXT_ADD_{suffix}"
    procedure = f"PY_HSQLDB_EXT_INSERT_{suffix}"

    try:
        assert external_db.scalar("VALUES CAST(? AS INTEGER)", [123]) == 123

        external_db.execute(f"CREATE TABLE {table}(id INTEGER, note VARCHAR(40))")
        external_db.execute(
            f"CREATE FUNCTION {function}(in_value INTEGER) "
            "RETURNS INTEGER "
            "RETURN in_value + 1"
        )
        external_db.execute(
            f"CREATE PROCEDURE {procedure}(IN in_id INTEGER, IN in_note VARCHAR(40)) "
            "MODIFIES SQL DATA "
            f"INSERT INTO {table} VALUES(in_id, in_note)"
        )

        assert external_db.scalar(f"VALUES {function}(CAST(? AS INTEGER))", [41]) == 42
        external_db.execute(f"CALL {procedure}(CAST(? AS INTEGER), CAST(? AS VARCHAR(40)))", [7, "routine"])
        assert external_db.fetchall(f"SELECT id, note FROM {table} ORDER BY id") == [(7, "routine")]
    finally:
        for sql in (
            f"DROP PROCEDURE IF EXISTS {procedure}",
            f"DROP FUNCTION IF EXISTS {function}",
            f"DROP TABLE IF EXISTS {table}",
        ):
            try:
                external_db.execute(sql)
            except Exception:
                pass
