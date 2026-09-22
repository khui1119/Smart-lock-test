#!/bin/sh
# DeviceTest cloud service manager. No root permission required.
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
SMARTLOCK_SERVER=${CLOUD_SERVER:-$SMARTLOCK_ROOT/devicetest-server.pyz}
SMARTLOCK_WEB=${CLOUD_WEB_ZIP:-$SMARTLOCK_ROOT/devicetest-web.zip}
SMARTLOCK_BRIDGE=${CLOUD_BRIDGE:-$SMARTLOCK_ROOT/downloads/DeviceTestBridge.exe}
SMARTLOCK_RUN_DIR=${CLOUD_RUN_DIR:-$SMARTLOCK_ROOT/data}
SMARTLOCK_PID_FILE=$SMARTLOCK_RUN_DIR/cloud.pid
SMARTLOCK_LOG_FILE=${CLOUD_LOG_FILE:-$SMARTLOCK_RUN_DIR/cloud.log}
if [ ! -f "$SMARTLOCK_CONFIG" ]; then
    printf '%s\n' 'Missing config/server.toml. Copy config/server.example.toml and fill in MySQL settings.' >&2
    exit 1
fi
check_runtime() {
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
}

running_pid() {
    pid=$(cat "$SMARTLOCK_PID_FILE" 2>/dev/null || true)
    case "$pid" in
        *[!0-9]*|'') pid=;;
        *)
            if kill -0 "$pid" 2>/dev/null; then
                case "$(ps -p "$pid" -o args= 2>/dev/null || true)" in
                    *"$SMARTLOCK_ROOT/cloud_server.py"*|*"$SMARTLOCK_SERVER"*) printf '%s\n' "$pid"; return 0;;
                esac
            fi;;
    esac
    if command -v pgrep >/dev/null 2>&1; then
        for pid in $(pgrep -f "$SMARTLOCK_ROOT/cloud_server.py|$SMARTLOCK_SERVER" 2>/dev/null || true); do
            case "$(ps -p "$pid" -o args= 2>/dev/null || true)" in
                *"$SMARTLOCK_ROOT/cloud_server.py"*|*"$SMARTLOCK_SERVER"*) printf '%s\n' "$pid"; return 0;;
            esac
        done
    fi
    return 1
}

start_service() {
    mkdir -p "$SMARTLOCK_RUN_DIR"
    if pid=$(running_pid); then
        printf 'DeviceTest cloud is already running (PID %s).\n' "$pid"
        return 0
    fi
    rm -f "$SMARTLOCK_PID_FILE"
    check_runtime
    umask 077
    if [ -f "$SMARTLOCK_SERVER" ]; then
        nohup "$SMARTLOCK_PYTHON" "$SMARTLOCK_SERVER" --config "$SMARTLOCK_CONFIG" --web-zip "$SMARTLOCK_WEB" --bridge-path "$SMARTLOCK_BRIDGE" >"$SMARTLOCK_LOG_FILE" 2>&1 </dev/null &
    else
        nohup "$SMARTLOCK_PYTHON" -u "$SMARTLOCK_ROOT/cloud_server.py" --config "$SMARTLOCK_CONFIG" --bridge-path "$SMARTLOCK_BRIDGE" >"$SMARTLOCK_LOG_FILE" 2>&1 </dev/null &
    fi
    pid=$!
    printf '%s\n' "$pid" >"$SMARTLOCK_PID_FILE"
    sleep 1
    if ! kill -0 "$pid" 2>/dev/null; then
        rm -f "$SMARTLOCK_PID_FILE"
        printf '%s\n' "Start failed. Check $SMARTLOCK_LOG_FILE" >&2
        tail -n 30 "$SMARTLOCK_LOG_FILE" >&2 || true
        return 1
    fi
    printf 'DeviceTest cloud started (PID %s). Log: %s\n' "$pid" "$SMARTLOCK_LOG_FILE"
}

stop_service() {
    if ! pid=$(running_pid); then
        rm -f "$SMARTLOCK_PID_FILE"
        printf '%s\n' 'DeviceTest cloud is not running.'
        return 0
    fi
    kill "$pid"
    count=0
    while kill -0 "$pid" 2>/dev/null && [ "$count" -lt 30 ]; do
        sleep 1
        count=$((count + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
        kill -KILL "$pid"
    fi
    rm -f "$SMARTLOCK_PID_FILE"
    printf '%s\n' 'DeviceTest cloud stopped.'
}

command=${1:-start}
case "$command" in
    start) start_service;;
    stop) stop_service;;
    restart) stop_service; start_service;;
    status)
        if pid=$(running_pid); then printf 'DeviceTest cloud is running (PID %s).\n' "$pid"; else printf '%s\n' 'DeviceTest cloud is not running.'; exit 1; fi;;
    foreground)
        shift; check_runtime; umask 077
        if [ -f "$SMARTLOCK_SERVER" ]; then
            exec "$SMARTLOCK_PYTHON" "$SMARTLOCK_SERVER" --config "$SMARTLOCK_CONFIG" --web-zip "$SMARTLOCK_WEB" --bridge-path "$SMARTLOCK_BRIDGE" "$@"
        else
            exec "$SMARTLOCK_PYTHON" -u "$SMARTLOCK_ROOT/cloud_server.py" --config "$SMARTLOCK_CONFIG" --bridge-path "$SMARTLOCK_BRIDGE" "$@"
        fi;;
    *)
        check_runtime; umask 077
        if [ -f "$SMARTLOCK_SERVER" ]; then
            exec "$SMARTLOCK_PYTHON" "$SMARTLOCK_SERVER" --config "$SMARTLOCK_CONFIG" --web-zip "$SMARTLOCK_WEB" --bridge-path "$SMARTLOCK_BRIDGE" "$@"
        else
            exec "$SMARTLOCK_PYTHON" -u "$SMARTLOCK_ROOT/cloud_server.py" --config "$SMARTLOCK_CONFIG" --bridge-path "$SMARTLOCK_BRIDGE" "$@"
        fi;;
esac
