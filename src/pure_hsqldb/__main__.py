from __future__ import annotations

import argparse
import getpass
import json
import os
import sys

from .client import HSQLDB


def _read_password(args: argparse.Namespace) -> str:
    if args.password_env:
        return os.environ.get(args.password_env, "")
    if args.password_stdin:
        return sys.stdin.readline().rstrip("\n")
    if args.prompt_password:
        return getpass.getpass("HSQLDB password: ")
    return ""


def main() -> None:
    parser = argparse.ArgumentParser(description="Pure Python HSQLDB hsql:// client")
    parser.add_argument("--url", help="jdbc:hsqldb:hsql://host:port/database")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9001)
    parser.add_argument("--database", default="")
    parser.add_argument("--user", default=os.environ.get("HSQLDB_USER", ""))
    parser.add_argument("--password-env", metavar="NAME")
    parser.add_argument("--password-stdin", action="store_true")
    parser.add_argument("--prompt-password", action="store_true")
    parser.add_argument("--sql", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    password = _read_password(args)
    db = HSQLDB.from_url(args.url, user=args.user, password=password) if args.url else HSQLDB(
        host=args.host,
        port=args.port,
        database=args.database,
        user=args.user,
        password=password,
    )

    with db:
        result = db.execute(args.sql)
        if args.json:
            print(json.dumps(result.dicts(), ensure_ascii=False, default=str, indent=2))
            return
        if result.columns:
            print("\t".join(result.columns))
        for row in result.rows:
            print("\t".join("" if value is None else str(value) for value in row))
        if not result.rows and result.update_count:
            print(f"update_count={result.update_count}")


if __name__ == "__main__":
    main()
