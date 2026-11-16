#!/bin/bash
set -euo pipefail
umask 077
package_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
target_dir=${1:-/www/websites/DeviceTest}
account=${2:-admin}
target_dir=$(cd -- "$target_dir" && pwd)
python="$target_dir/.venv-cloud/bin/python"
test -x "$python" || { echo '缺少服务器 .venv-cloud/bin/python'; exit 1; }
test -f "$target_dir/config/server.toml"
cd "$package_dir"
sha256sum -c SHA256SUMS
"$python" -m pip install -r "$package_dir/requirements-cloud.txt"
# Preview conflicts before stopping the existing service or replacing program files.
"$python" "$package_dir/import_model_data.py" --config "$target_dir/config/server.toml" \
    --data "$package_dir/model-data.json" --account "$account"
bash "$target_dir/start_server.sh" stop
backup_dir="$target_dir/update-backups/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir/downloads"
for name in devicetest-server.pyz devicetest-web.zip start_server.sh requirements-cloud.txt; do
    test ! -f "$target_dir/$name" || cp -p "$target_dir/$name" "$backup_dir/$name"
done
cp -p "$target_dir/config/server.toml" "$backup_dir/server.toml"
test ! -f "$target_dir/downloads/DeviceTestBridge.exe" || cp -p "$target_dir/downloads/DeviceTestBridge.exe" "$backup_dir/downloads/DeviceTestBridge.exe"
echo "原程序备份：$backup_dir"
for name in devicetest-server.pyz devicetest-web.zip start_server.sh requirements-cloud.txt; do
    install -m 0644 "$package_dir/$name" "$target_dir/$name"
done
mkdir -p "$target_dir/downloads"
install -m 0644 "$package_dir/downloads/DeviceTestBridge.exe" "$target_dir/downloads/DeviceTestBridge.exe"
# The importer rechecks the plan, saves encrypted originals, and commits as one transaction.
"$python" "$package_dir/import_model_data.py" --config "$target_dir/config/server.toml" \
    --data "$package_dir/model-data.json" --account "$account" --apply
cd "$target_dir"
bash start_server.sh --check-db
bash start_server.sh start
bash start_server.sh status
port=$("$python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1],"rb")).get("server",{}).get("port",8080))' config/server.toml)
curl --fail "http://127.0.0.1:$port/health"
echo
echo '更新完成。浏览器 Ctrl+F5；关闭旧设备桥，从平台重新下载并连接新版设备桥。'
