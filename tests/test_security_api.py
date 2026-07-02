from __future__ import annotations

import inspect

import pytest

from pure_hsqldb import HSQLDB
from pure_hsqldb.dbapi import connect


def test_hsqldb_repr_redacts_password() -> None:
    sensitive = "pw-" + "redacted-check"
    client = HSQLDB(host="db.example.invalid", port=9001, database="example", user="demo", password=sensitive)

    text = repr(client)

    assert sensitive not in text
    assert "password=<redacted>" in text


def test_url_parser_rejects_embedded_credentials_without_leaking_them() -> None:
    sensitive = "pw-" + "url-check"
    with pytest.raises(ValueError) as excinfo:
        HSQLDB.from_url(f"hsql://account:{sensitive}@db.example.invalid:9001/example", user="demo")

    message = str(excinfo.value)
    assert sensitive not in message
    assert f"user:{sensitive}@" not in message


def test_url_parser_accepts_plain_hsql_url() -> None:
    client = HSQLDB.from_url("hsql://db.example.invalid:9010/example", user="demo")

    assert client.host == "db.example.invalid"
    assert client.port == 9010
    assert client.database == "example"


def test_url_parser_normalizes_database_alias_to_lowercase() -> None:
    client = HSQLDB.from_url("hsql://db.example.invalid:9010/MixedCase", user="demo")

    assert client.database == "mixedcase"


def test_public_connectors_do_not_default_username() -> None:
    hsqldb_sig = inspect.signature(HSQLDB)
    from_url_sig = inspect.signature(HSQLDB.from_url)
    dbapi_sig = inspect.signature(connect)

    assert hsqldb_sig.parameters["user"].default == ""
    assert from_url_sig.parameters["user"].default == ""
    assert dbapi_sig.parameters["user"].default == ""
