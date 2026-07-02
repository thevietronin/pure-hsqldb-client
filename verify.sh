#!/usr/bin/env bash
set -euo pipefail

PYTHON_BIN="${PYTHON:-python3}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

cleanup_caches() {
  find . -type d \( -name '__pycache__' -o -name '.pytest_cache' -o -name '.mypy_cache' -o -name '.ruff_cache' \) -prune -exec rm -rf {} +
  find . -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete
}

cleanup_caches

"$PYTHON_BIN" -m compileall -q src tests examples
"$PYTHON_BIN" -m pytest -q
cleanup_caches

if find . -type f \( -name '*.jar' -o -name '*.class' -o -name '*.java' \) -print | grep -q .; then
  echo "binary or Java artifact found in source tree" >&2
  find . -type f \( -name '*.jar' -o -name '*.class' -o -name '*.java' \) -print >&2
  exit 1
fi

if rg -n -i -uu 'manager99|CRX|opencrx|\bsa\b|/home/student|/mnt/data|BEGIN:VCARD|vcard|jdbc:hsqldb:[^\n]*(user|password|;user=|;password=)|secret|token|api_key|passwd|\b10\.[0-9]{1,3}\.|\b192\.168\.|\b172\.(1[6-9]|2[0-9]|3[0-1])\.' README.md pyproject.toml src tests examples; then
  echo "high-risk sensitive pattern found" >&2
  exit 1
fi

if rg -n -uu -- '--password(\s|=|$)' README.md src tests examples; then
  echo "raw CLI password option found" >&2
  exit 1
fi

rm -rf build dist ./*.egg-info src/*.egg-info
BUILD_VENV="$(mktemp -d)"
SMOKE_VENV="$(mktemp -d)"
trap 'rm -rf "$BUILD_VENV" "$SMOKE_VENV"' EXIT

"$PYTHON_BIN" -m venv "$BUILD_VENV"
"$BUILD_VENV/bin/python" -m pip install -q --upgrade pip build
"$BUILD_VENV/bin/python" -m build

"$PYTHON_BIN" - <<'PY'
from pathlib import Path
import sys
import zipfile

bad_suffixes = (".jar", ".class", ".java")
for artifact in Path("dist").glob("*"):
    if artifact.suffix not in {".whl", ".gz"}:
        continue
    opener = zipfile.ZipFile
    if artifact.suffix == ".gz":
        import tarfile
        with tarfile.open(artifact, "r:gz") as tf:
            names = tf.getnames()
    else:
        with opener(artifact) as zf:
            names = zf.namelist()
    bad = [name for name in names if name.endswith(bad_suffixes)]
    if bad:
        print(f"{artifact} contains forbidden artifacts: {bad}", file=sys.stderr)
        sys.exit(1)
PY

"$PYTHON_BIN" -m venv "$SMOKE_VENV"
"$SMOKE_VENV/bin/python" -m pip install -q --upgrade pip
"$SMOKE_VENV/bin/python" -m pip install -q dist/*.whl
"$SMOKE_VENV/bin/python" - <<'PY'
import pure_hsqldb
from pure_hsqldb import HSQLDB

client = HSQLDB.from_url("hsql://example.invalid:9001/example", user="demo", password="value")
assert "value" not in repr(client)
assert pure_hsqldb.connect
PY
"$SMOKE_VENV/bin/pure-hsqldb" --help >/dev/null

cleanup_caches
echo "verify.sh passed"
