#!/bin/sh
# Foreground service; supports nohup/systemd without requiring root.
set -eu
SMARTLOCK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SMARTLOCK_ROOT"
if [ -n "${PYTHON:-}" ]; then
    SMARTLOCK_PYTHON=$PYTHON
elif [ -x "$SMARTLOCK_ROOT/.venv-cloud/bin/python" ]; then
    SMARTLOCK_PYTHON="$SMARTLOCK_ROOT/.venv-cloud/bin/python"
else
    SMARTLOCK_PYTHON=python3
fi
SMARTLOCK_CONFIG=${CLOUD_CONFIG:-$SMARTLOCK_ROOT/config/server.toml}
if [ ! -f "$SMARTLOCK_CONFIG" ]; then
    printf '%s\n' 'Missing config/server.toml. Copy config/server.example.toml and fill in MySQL settings.' >&2
    exit 1
fi
"$SMARTLOCK_PYTHON" - <<'PY'
import sys
if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11+ is required. Set PYTHON to its executable path.")
try:
    import pymysql
    from Crypto.Cipher import AES
except ImportError:
    raise SystemExit("Missing cloud dependencies. Run: python3 -m pip install --user -r requirements-cloud.txt")
PY
umask 077
exec "$SMARTLOCK_PYTHON" -u "$SMARTLOCK_ROOT/cloud_server.py" --config "$SMARTLOCK_CONFIG" "$@"
