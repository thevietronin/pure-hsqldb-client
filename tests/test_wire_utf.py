from pure_hsqldb.wire import encode_hsql_utf, decode_hsql_utf


def test_hsqldb_modified_utf_roundtrip_ascii_unicode_nul_emoji():
    values = ["", "abc", "Tiếng Việt", "nul\x00byte", "emoji 😀"]
    for value in values:
        assert decode_hsql_utf(encode_hsql_utf(value)) == value


def test_hsqldb_modified_utf_nul_is_not_raw_zero():
    assert encode_hsql_utf("\x00") == b"\xc0\x80"
