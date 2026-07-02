from __future__ import annotations

import os
import socket
import subprocess
import time
from decimal import Decimal
import datetime as dt

import pytest

from pure_hsqldb import HSQLDB, HSQLDBError
from pure_hsqldb.dbapi import connect as dbapi_connect
from pure_hsqldb.types import BitString, IntervalMonth, IntervalSecond

pytestmark = pytest.mark.integration


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def hsqldb_server():
    jar = os.environ.get("HSQLDB_JAR")
    if not jar or not os.path.exists(jar):
        pytest.skip("set HSQLDB_JAR to run integration tests")
    user = os.environ.get("HSQLDB_TEST_USER")
    if user is None:
        pytest.skip("set HSQLDB_TEST_USER to run integration tests")
    port = _free_port()
    dbname = f"db_{port}"
    proc = subprocess.Popen(
        [
            "java",
            "-cp",
            jar,
            "org.hsqldb.server.Server",
            "--database.0",
            f"mem:pytest_{port}",
            "--dbname.0",
            dbname,
            "--port",
            str(port),
            "--silent",
            "true",
            "--trace",
            "false",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for _ in range(100):
            if proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                raise RuntimeError(f"HSQLDB server exited early: {out}")
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=0.2)
                s.close()
                break
            except OSError:
                time.sleep(0.05)
        else:
            raise RuntimeError("HSQLDB server did not accept TCP connections")
        yield f"jdbc:hsqldb:hsql://127.0.0.1:{port}/{dbname}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture()
def db(hsqldb_server):
    with HSQLDB.from_url(
        hsqldb_server,
        user=os.environ["HSQLDB_TEST_USER"],
        password=os.environ.get("HSQLDB_TEST_PASSWORD", ""),
    ) as conn:
        yield conn


def test_connect_and_scalar(db):
    assert db.scalar("VALUES 1") == 1
    assert db.database_name


def test_login_failure_raises_clean_error(hsqldb_server):
    sensitive = "pw-" + "login-check"
    with pytest.raises(HSQLDBError) as excinfo:
        HSQLDB.from_url(hsqldb_server, user=os.environ["HSQLDB_TEST_USER"], password=sensitive).connect()

    assert sensitive not in str(excinfo.value)
    assert excinfo.value.code


def test_crud_and_empty_result_set(db):
    db.execute("DROP TABLE IF EXISTS CRUD_T")
    db.execute("CREATE TABLE CRUD_T(id INTEGER PRIMARY KEY, name VARCHAR(20))")
    assert db.execute("INSERT INTO CRUD_T VALUES(1, 'one')").update_count == 1
    assert db.execute("UPDATE CRUD_T SET name = 'uno' WHERE id = 1").update_count == 1
    assert db.fetchall("SELECT name FROM CRUD_T WHERE id = 1") == [("uno",)]
    assert db.fetchall("SELECT name FROM CRUD_T WHERE id = 99") == []
    assert db.execute("DELETE FROM CRUD_T WHERE id = 1").update_count == 1


def test_transaction_commit_and_rollback(db):
    db.execute("DROP TABLE IF EXISTS TX_T")
    db.execute("CREATE TABLE TX_T(id INTEGER)")
    db.set_autocommit(False)
    try:
        db.execute("INSERT INTO TX_T VALUES(1)")
        db.rollback()
        assert db.fetchall("SELECT id FROM TX_T") == []
        db.execute("INSERT INTO TX_T VALUES(2)")
        db.commit()
        assert db.fetchall("SELECT id FROM TX_T") == [(2,)]
    finally:
        db.set_autocommit(True)


def test_common_scalar_binary_bit_array_types(db):
    db.execute("DROP TABLE IF EXISTS T")
    db.execute(
        "CREATE TABLE T("
        "ti TINYINT, si SMALLINT, i INTEGER, bi BIGINT, "
        "r REAL, f FLOAT, d DOUBLE, decv DECIMAL(10,2), "
        "bo BOOLEAN, ch CHAR(3), vc VARCHAR(100), "
        "day DATE, tm TIME(6), ts TIMESTAMP(6), "
        "bin VARBINARY(4), bitv BIT VARYING(8), arr INTEGER ARRAY)"
    )
    db.execute(
        "INSERT INTO T VALUES("
        "-5, 1234, 42, 922337203685477580, "
        "1.25, 2.5, 3.75, 123.45, TRUE, 'abc', 'hello', "
        "DATE '2024-01-02', TIME '03:04:05.123456', "
        "TIMESTAMP '2024-01-02 03:04:05.123456', "
        "X'010203', B'10101010', ARRAY[1,2,NULL])"
    )
    row = db.fetchall("SELECT * FROM T")[0]
    assert row[:11] == (-5, 1234, 42, 922337203685477580, 1.25, 2.5, 3.75, Decimal("123.45"), True, "abc", "hello")
    assert row[11] == dt.date(2024, 1, 2)
    assert row[12] == dt.time(3, 4, 5, 123456)
    assert row[13] == dt.datetime(2024, 1, 2, 3, 4, 5, 123456)
    assert row[14] == b"\x01\x02\x03"
    assert isinstance(row[15], BitString)
    assert row[15].to01() == "10101010"
    assert row[16] == (1, 2, None)


def test_unicode_nul_and_supplementary_codepoint(db):
    db.execute("DROP TABLE IF EXISTS U")
    db.execute("CREATE TABLE U(s VARCHAR(100))")
    values = ["Tiếng Việt", "emoji 😀", "nul" + chr(0) + "x"]
    for value in values:
        db.execute("INSERT INTO U VALUES('" + value.replace("'", "''") + "')")
    got = [r[0] for r in db.fetchall("SELECT s FROM U ORDER BY s")]
    assert got == sorted(values)


def test_time_with_timezone_interval_types(db):
    row = db.fetchall(
        "VALUES ("
        "TIME '03:04:05+02:00', "
        "TIMESTAMP '2024-01-02 03:04:05+02:00', "
        "CAST(INTERVAL '1-2' YEAR TO MONTH AS INTERVAL YEAR TO MONTH), "
        "CAST(INTERVAL '3 04:05:06.123456' DAY TO SECOND AS INTERVAL DAY TO SECOND))"
    )[0]
    assert row[0] == dt.time(3, 4, 5, tzinfo=dt.timezone(dt.timedelta(hours=2)))
    assert row[1] == dt.datetime(2024, 1, 2, 3, 4, 5, tzinfo=dt.timezone(dt.timedelta(hours=2)))
    assert row[2] == IntervalMonth(14)
    assert row[3] == IntervalSecond(273906, 123456000)


def test_fetch_size_fetches_all_blocks(db):
    db.execute("DROP TABLE IF EXISTS MANY")
    db.execute("CREATE TABLE MANY(id INTEGER)")
    for i in range(25):
        db.execute(f"INSERT INTO MANY VALUES({i})")
    res = db.execute("SELECT id FROM MANY ORDER BY id", fetch_size=7)
    assert [r[0] for r in res.rows] == list(range(25))
    assert res.raw is not None and res.raw.total_size == 25


@pytest.mark.parametrize("fetch_size", [0, 1, 3, 128])
def test_fetch_size_edges(db, fetch_size):
    db.execute("DROP TABLE IF EXISTS FETCH_EDGE")
    db.execute("CREATE TABLE FETCH_EDGE(id INTEGER)")
    for i in range(5):
        db.execute(f"INSERT INTO FETCH_EDGE VALUES({i})")

    rows = db.execute("SELECT id FROM FETCH_EDGE ORDER BY id", fetch_size=fetch_size).rows

    assert rows == [(0,), (1,), (2,), (3,), (4,)]


def test_dbapi_qmark_and_error(hsqldb_server):
    conn = dbapi_connect(
        url=hsqldb_server,
        user=os.environ["HSQLDB_TEST_USER"],
        password=os.environ.get("HSQLDB_TEST_PASSWORD", ""),
    )
    try:
        cur = conn.cursor()
        cur.execute("VALUES CAST(? AS INTEGER)", [123])
        assert cur.fetchone() == (123,)
        with pytest.raises(Exception):
            cur.execute("SELECT * FROM no_such_table")
    finally:
        conn.close()


def test_dbapi_executemany(hsqldb_server):
    conn = dbapi_connect(
        url=hsqldb_server,
        user=os.environ["HSQLDB_TEST_USER"],
        password=os.environ.get("HSQLDB_TEST_PASSWORD", ""),
    )
    try:
        cur = conn.cursor()
        cur.execute("DROP TABLE IF EXISTS MANY_INSERTS")
        cur.execute("CREATE TABLE MANY_INSERTS(id INTEGER, name VARCHAR(20))")
        cur.executemany(
            "INSERT INTO MANY_INSERTS VALUES(CAST(? AS INTEGER), CAST(? AS VARCHAR(20)))",
            [(1, "one"), (2, "two"), (3, "three")],
        )
        assert cur.rowcount == 3
        cur.execute("SELECT name FROM MANY_INSERTS ORDER BY id")
        assert cur.fetchall() == [("one",), ("two",), ("three",)]
    finally:
        conn.close()


def test_server_side_prepared_statement(db):
    db.execute("DROP TABLE IF EXISTS P")
    db.execute("CREATE TABLE P(id INTEGER, name VARCHAR(40))")
    with db.prepare("INSERT INTO P VALUES(CAST(? AS INTEGER), CAST(? AS VARCHAR(40)))") as stmt:
        stmt.execute([1, "alpha"])
        stmt.execute([2, "beta"])
    assert db.fetchall("SELECT id, name FROM P ORDER BY id") == [(1, "alpha"), (2, "beta")]
    assert db.scalar("SELECT name FROM P WHERE id = CAST(? AS INTEGER)", [2]) == "beta"


def test_sql_function_create_and_call(db):
    db.execute("DROP FUNCTION IF EXISTS FN_ADD_ONE")
    db.execute(
        "CREATE FUNCTION FN_ADD_ONE(in_value INTEGER) "
        "RETURNS INTEGER "
        "RETURN in_value + 1"
    )

    assert db.scalar("VALUES FN_ADD_ONE(CAST(? AS INTEGER))", [41]) == 42


def test_sql_procedure_create_call_and_side_effect(db):
    db.execute("DROP TABLE IF EXISTS PROC_LOG")
    db.execute("CREATE TABLE PROC_LOG(id INTEGER, note VARCHAR(40))")
    db.execute("DROP PROCEDURE IF EXISTS PROC_INSERT_LOG")
    db.execute(
        "CREATE PROCEDURE PROC_INSERT_LOG(IN in_id INTEGER, IN in_note VARCHAR(40)) "
        "MODIFIES SQL DATA "
        "INSERT INTO PROC_LOG VALUES(in_id, in_note)"
    )

    result = db.execute("CALL PROC_INSERT_LOG(CAST(? AS INTEGER), CAST(? AS VARCHAR(40)))", [7, "routine"])

    assert result.update_count in (0, 1)
    assert db.fetchall("SELECT id, note FROM PROC_LOG ORDER BY id") == [(7, "routine")]


def test_routine_error_raises_clean_exception(db):
    db.execute("DROP FUNCTION IF EXISTS FN_FAIL_DIVIDE")
    db.execute(
        "CREATE FUNCTION FN_FAIL_DIVIDE(in_value INTEGER) "
        "RETURNS INTEGER "
        "RETURN 10 / in_value"
    )

    with pytest.raises(HSQLDBError) as excinfo:
        db.scalar("VALUES FN_FAIL_DIVIDE(CAST(? AS INTEGER))", [0])

    assert "HSQLDB error" not in str(excinfo.value)
