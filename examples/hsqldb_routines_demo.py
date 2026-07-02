#!/usr/bin/env python3
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

try:
    from pure_hsqldb import HSQLDB
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from pure_hsqldb import HSQLDB


def read_password(args: argparse.Namespace) -> str:
    if args.password_env:
        return os.environ.get(args.password_env, "")
    if args.password_stdin:
        return sys.stdin.readline().rstrip("\n")
    if args.prompt_password:
        return getpass.getpass("HSQLDB password: ")
    return os.environ.get("HSQLDB_PASSWORD", "")


def emit(args: argparse.Namespace, event: str, **fields: Any) -> None:
    payload = {"event": event, **fields}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, default=str))
        return
    details = " ".join(f"{key}={value!r}" for key, value in fields.items())
    print(f"{event}: {details}" if details else event)


def cleanup(db: HSQLDB, table: str, function: str, procedure: str) -> None:
    for sql in (
        f"DROP PROCEDURE IF EXISTS {procedure}",
        f"DROP FUNCTION IF EXISTS {function}",
        f"DROP TABLE IF EXISTS {table}",
    ):
        try:
            db.execute(sql)
        except Exception:
            pass


def run_demo(args: argparse.Namespace) -> None:
    suffix = uuid.uuid4().hex[:8].upper()
    table = f"{args.object_prefix}_LOG_{suffix}"
    function = f"{args.object_prefix}_ADD_ONE_{suffix}"
    procedure = f"{args.object_prefix}_INSERT_LOG_{suffix}"

    password = read_password(args)

    with HSQLDB.from_url(args.url, user=args.user, password=password, timeout=args.timeout) as db:
        if not args.keep:
            cleanup(db, table, function, procedure)

        emit(args, "connected")

        scalar = db.scalar("VALUES CAST(? AS INTEGER)", [123])
        emit(args, "prepared_scalar", value=scalar)

        db.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, note VARCHAR(80))")
        emit(args, "create_table", name=table)

        with db.prepare(f"INSERT INTO {table} VALUES(CAST(? AS INTEGER), CAST(? AS VARCHAR(80)))") as stmt:
            stmt.execute([1, "first"])
            stmt.execute([2, "second"])
        emit(args, "prepared_insert", count=2)

        rows = db.fetchall(f"SELECT id, note FROM {table} ORDER BY id")
        emit(args, "select_after_insert", rows=rows)

        db.execute(f"UPDATE {table} SET note = CAST(? AS VARCHAR(80)) WHERE id = CAST(? AS INTEGER)", ["updated", 2])
        rows = db.fetchall(f"SELECT id, note FROM {table} ORDER BY id")
        emit(args, "select_after_update", rows=rows)

        db.set_autocommit(False)
        try:
            db.execute(f"INSERT INTO {table} VALUES(3, 'rolled back')")
            db.rollback()
            rows = db.fetchall(f"SELECT id, note FROM {table} ORDER BY id")
            emit(args, "select_after_rollback", rows=rows)

            db.execute(f"INSERT INTO {table} VALUES(3, 'committed')")
            db.commit()
            rows = db.fetchall(f"SELECT id, note FROM {table} ORDER BY id")
            emit(args, "select_after_commit", rows=rows)
        finally:
            db.set_autocommit(True)

        db.execute(
            f"CREATE FUNCTION {function}(in_value INTEGER) "
            "RETURNS INTEGER "
            "RETURN in_value + 1"
        )
        value = db.scalar(f"VALUES {function}(CAST(? AS INTEGER))", [41])
        emit(args, "call_function", name=function, value=value)

        db.execute(
            f"CREATE PROCEDURE {procedure}(IN in_id INTEGER, IN in_note VARCHAR(80)) "
            "MODIFIES SQL DATA "
            f"INSERT INTO {table} VALUES(in_id, in_note)"
        )
        db.execute(f"CALL {procedure}(CAST(? AS INTEGER), CAST(? AS VARCHAR(80)))", [4, "from procedure"])
        rows = db.fetchall(f"SELECT id, note FROM {table} ORDER BY id")
        emit(args, "call_procedure", name=procedure, rows=rows)

        db.execute(f"DELETE FROM {table} WHERE id = CAST(? AS INTEGER)", [1])
        rows = db.fetchall(f"SELECT id, note FROM {table} ORDER BY id")
        emit(args, "select_after_delete", rows=rows)

        if args.keep:
            emit(args, "kept_objects", table=table, function=function, procedure=procedure)
        else:
            cleanup(db, table, function, procedure)
            emit(args, "cleanup_complete")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run an HSQLDB table/function/procedure demo.")
    parser.add_argument("--url", default=os.environ.get("HSQLDB_URL"), help="hsql://<host>:<port>/<database>")
    parser.add_argument("--user", default=os.environ.get("HSQLDB_USER", ""))
    parser.add_argument("--password-env", metavar="NAME", default="HSQLDB_PASSWORD")
    parser.add_argument("--password-stdin", action="store_true")
    parser.add_argument("--prompt-password", action="store_true")
    parser.add_argument("--timeout", type=float, default=float(os.environ.get("HSQLDB_TIMEOUT", "10")))
    parser.add_argument("--object-prefix", default="PY_HSQLDB_DEMO")
    parser.add_argument("--keep", action="store_true", help="keep created demo objects instead of dropping them")
    parser.add_argument("--json", action="store_true", help="emit newline-delimited JSON events")
    args = parser.parse_args()

    if not args.url:
        parser.error("set HSQLDB_URL or pass --url")
    if not args.user:
        parser.error("set HSQLDB_USER or pass --user")

    run_demo(args)


if __name__ == "__main__":
    main()
