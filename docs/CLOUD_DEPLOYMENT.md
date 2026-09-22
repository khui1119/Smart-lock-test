# DeviceTest 云服务器部署手册

适用环境：CentOS 7、Python 3.11、MySQL 5.7，默认目录 `/www/websites/DeviceTest`，HTTP 端口 `8766`。无需 Docker。

## 首次部署

发布包由 `scripts/build_cloud_packages.py` 生成，包含以下独立文件：`devicetest-first-deploy.zip`（首次部署）、`devicetest-daily-update.zip`（日常更新）、`devicetest-device-bridge-update.zip`（仅设备桥更新），以及其中的 `devicetest-server.pyz` 和 `devicetest-web.zip`。后端 pyz 会直接读取前端 ZIP，无需解压网页资源。

在 Windows PowerShell 上传首次部署包：

```powershell
scp -i "C:\密钥目录\私钥文件" "E:\部署包目录\devicetest-first-deploy.zip" 用户名@服务器公网IP:~/
```

私钥有口令时按提示输入。登录服务器后执行：

```bash
sudo mkdir -p /www/websites/DeviceTest
sudo python3 -m zipfile -e ~/devicetest-first-deploy.zip /www/websites/DeviceTest
sudo chown -R "$(id -un):$(id -gn)" /www/websites/DeviceTest
cd /www/websites/DeviceTest
python3 -m venv .venv-cloud
.venv-cloud/bin/python -m pip install -r requirements-cloud.txt
```

创建 MySQL 数据库。密码请自行随机生成，不要使用示例文字：

```sql
CREATE DATABASE device_test CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE USER 'device_test_app'@'127.0.0.1' IDENTIFIED BY '随机数据库密码';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX
ON device_test.* TO 'device_test_app'@'127.0.0.1';
FLUSH PRIVILEGES;
```

复制并编辑配置：

```bash
cp config/server.example.toml config/server.toml
chmod 600 config/server.toml
vi config/server.toml
```

```toml
[server]
host = "0.0.0.0"
port = 8766
secure_cookies = false

[database]
engine = "mysql"
host = "127.0.0.1"
port = 3306
name = "device_test"
user = "device_test_app"
password = "随机数据库密码"

[storage]
data_dir = "../data"
```

`data` 会自动创建，用于主密钥、报告和加密资源。账号、角色和平台配置保存在 MySQL。MySQL 与 `data/master.key` 必须一起备份。

检查配置、创建唯一的系统管理员 `admin` 并启动：

```bash
bash start_server.sh --check-config
bash start_server.sh --check-db
bash start_server.sh --create-user admin --role admin
bash start_server.sh start
bash start_server.sh status
curl --fail http://127.0.0.1:8766/health
```

平台密码只要求非空。其他账号由管理员登录后在“用户管理”中创建。

首次部署只需开放一次服务器防火墙端口，并在云厂商安全组中放行 TCP `8766`：

```bash
sudo firewall-cmd --permanent --add-port=8766/tcp
sudo firewall-cmd --reload
```

浏览器访问 `http://服务器公网IP:8766`。MySQL 的 `3306` 不需要向公网开放。

## 使用方式

MQTT 测试由云服务器直接执行，因此页面填写的 Broker 地址必须能从 CentOS 服务器访问。

BLE 和串口设备连接在每位用户自己的 Windows 电脑上，需要轻量设备桥：

1. 登录平台，点击顶部“连接本机设备”。
2. 点击“下载设备桥”，运行下载的 `DeviceTestBridge.exe`。它会安装到当前用户目录并注册启动链接，不需要管理员权限或 Python。
3. 回到网页再次点击“连接本机设备”。网页会自动启动设备桥并完成一次性授权，无需复制配对码。

设备桥主动连接云服务器，Windows 电脑无需开放端口。更换电脑时关闭旧电脑上的设备桥，等待页面显示离线，再在新电脑执行以上步骤。

## 日常命令

```bash
cd /www/websites/DeviceTest
bash start_server.sh status
bash start_server.sh restart
bash start_server.sh stop
tail -n 100 data/cloud.log
```

## 日常更新、设备桥更新与回滚

日常更新只上传并解压 `devicetest-daily-update.zip`，然后执行 `bash start_server.sh restart`。更新包不包含 `config/server.toml`、`data/`、MySQL 数据库或设备桥，服务器上的持久数据不会被覆盖或删除。设备桥更新单独上传 `devicetest-device-bridge-update.zip`，替换 `downloads/DeviceTestBridge.exe` 后用户重新下载；前后端日常更新无需重复上传设备桥。

更新前按下方命令备份配置、数据和数据库；回滚时停止服务，恢复对应版本的 `devicetest-server.pyz`、`devicetest-web.zip`、`start_server.sh`，再恢复 `config/server.toml`、`data/` 和 MySQL 备份，最后执行 `bash start_server.sh start` 并检查 `/health`。

## 更新平台

先上传新版 `devicetest-daily-update.zip`。服务器上执行：

```bash
cd /www/websites/DeviceTest
backup_dir="$HOME/DeviceTest-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir"
cp config/server.toml "$backup_dir/server.toml"
tar -czf "$backup_dir/data.tgz" data
mysqldump --single-transaction --skip-lock-tables --protocol=TCP -h 127.0.0.1 -P 3306 -u device_test_app -p device_test > "$backup_dir/device_test.sql"

update_dir="$(mktemp -d)"
python3 -m zipfile -e ~/devicetest-daily-update.zip "$update_dir"
sudo cp -a "$update_dir"/. /www/websites/DeviceTest/
sudo chown -R "$(id -un):$(id -gn)" /www/websites/DeviceTest
rm -rf "$update_dir"
cd /www/websites/DeviceTest
.venv-cloud/bin/python -m pip install -r requirements-cloud.txt
bash start_server.sh --check-db
bash start_server.sh restart
curl --fail http://127.0.0.1:8766/health
```

覆盖更新不会删除现有 `config/server.toml`、MySQL 数据和 `data`。本次新增云端 MQTT 依赖 `paho-mqtt`，因此更新时不能省略依赖安装。更新后浏览器按 `Ctrl+F5`；新版设备桥已包含在平台下载入口中，用户重新下载安装即可升级。
