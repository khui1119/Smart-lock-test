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

后端通过 ZIP 读取接口加载 pyz 内的默认配置与型号种子。云端型号首次使用时写入数据库，此后以数据库中已发布的型号和能力配置执行 MQTT 测试。程序更新不会用包内默认型号覆盖数据库中的修改。本地文件模式的默认配置只在缺失时初始化到外部 `data/config/`、`data/profiles/`，已有内容保留。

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

MQTT 自动化的 Broker 连接区域提供“本机设备桥 / 云服务器”选择，默认本机设备桥，按账号保存。本机设备桥使用当前绑定 Windows 电脑的网络访问 Broker，适合局域网 Broker；云服务器使用服务器网络访问 Broker。测试或监听期间不能切换位置，重新选择后需重新开始会话。

出现 `[Errno 113] No route to host` 时，需从当前所选执行位置检查 Broker 的网络和防火墙。局域网 Broker 可选本机设备桥；选择云服务器时可在服务器执行 `nc -vz -w 5 192.168.10.137 1883` 检查 TCP 端口。查询超时则需进一步检查设备是否在线、回复 Topic 和 UUID/流水号是否匹配。

此功能使用设备桥通信版本 5。更新服务器程序和 `downloads/DeviceTestBridge.exe` 后，关闭电脑上旧设备桥，从网页下载并运行新版设备桥，再点击“连接本机设备”。云端继续管理型号、协议、用例审核与闭环，设备桥只接收经过校验的传输请求。旧 API 客户端未发送执行位置 Header 时继续使用云端通道。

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

## 日常更新

### 清理上次带数据更新的临时解压目录

更新成功并确认服务可用后，先列出 HOME 下的临时目录：

```bash
find "$HOME" -maxdepth 1 -type d -name 'DeviceTest-update-*' -print
```

将下面的目录名替换成上一步确认的完整目录名，只删除该解压目录：

```bash
rm -rI -- "$HOME/DeviceTest-update-实际日期时间"
```

不要删除 `/www/websites/DeviceTest`、`data`、`update-backups`、`import-backups`、数据库或 `master.key`。若解压时使用 `mktemp -d`，临时目录可能在 `/tmp`，需核实具体目录内容，不要批量清空 `/tmp`。

### 公网目录查询慢

管理页现使用 `/api/management/` 分页查询：导航返回摘要，列表按当前型号/协议、关键词和审核状态筛选后返回当前页，详情另行读取。云端读索引比较数据库中的加密写入指纹，任何共享协议或个人用例修改均触发失效；账号之间不共用个人目录。不需要为此迁移数据库或重新导入数据。

首次读取及修改后重建索引仍有数据量相关的成本；稳定目录的重复翻页只处理摘要，不重复计算全量执行校验。执行页只读取当前型号，执行时仍重新校验，不能使用管理列表状态代替执行授权。排查时应观察冷启动、重复翻页、编辑后刷新三种情况。

云端大型目录响应支持 gzip；浏览器自动协商，仍保留实时权限、版本检查和 `no-store`。可在浏览器开发工具的网络面板检查 `Content-Encoding: gzip`，分别观察等待首字节和内容下载耗时。若前者短而后者长，应优先检查带宽与压缩，不能直接判定数据库慢。此优化使用普通日常更新包，无需再次导入型号数据。

先上传新版 `devicetest-daily-update.zip`。服务器上执行：

```bash
cd /www/websites/DeviceTest
backup_dir="$HOME/DeviceTest-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir"
cp devicetest-server.pyz devicetest-web.zip start_server.sh requirements-cloud.txt "$backup_dir/"
cp config/server.toml "$backup_dir/server.toml"
tar -czf "$backup_dir/data.tgz" data
mysqldump --single-transaction --skip-lock-tables --protocol=TCP -h 127.0.0.1 -P 3306 -u device_test_app -p device_test > "$backup_dir/device_test.sql"

update_dir="$(mktemp -d)"
python3 -m zipfile -e ~/devicetest-daily-update.zip "$update_dir"
bash start_server.sh stop
sudo cp -a "$update_dir"/. /www/websites/DeviceTest/
sudo chown -R "$(id -un):$(id -gn)" /www/websites/DeviceTest
rm -rf "$update_dir"
cd /www/websites/DeviceTest
.venv-cloud/bin/python -m pip install -r requirements-cloud.txt
bash start_server.sh --check-db
bash start_server.sh restart
curl --fail http://127.0.0.1:8766/health
```

日常更新包只含后端 pyz、前端 ZIP、启动脚本和依赖清单，不含 `config/server.toml`、`data/`、`master.key`、MySQL 数据或 `DeviceTestBridge.exe`。覆盖解压不会删除这些持久内容。更新后浏览器按 `Ctrl+F5`。

### MQTT 提示 pyz 内型号配置无法读取

若测试提示 `profile store cannot be read: ...devicetest-server.pyz/profiles/device_profiles.json` 或 `Not a directory`，说明旧版后端把 ZIP 包内部路径当成普通目录读取。上传修复后的日常更新包，按上面的步骤停服务、覆盖程序文件并重新启动，沿用现有 Python 环境和数据库。

更新后登录页面，检查型号列表和默认连接参数可以加载，再执行测试。数据库中的已发布型号继续用于执行校验；已有账号、型号、报告和 `data/master.key` 保留。

## 设备桥更新

上传 `devicetest-device-bridge-update.zip` 后执行：

```bash
cd /www/websites/DeviceTest
bridge_backup="$HOME/DeviceTestBridge-$(date +%Y%m%d-%H%M%S).exe"
cp downloads/DeviceTestBridge.exe "$bridge_backup"
bridge_update_dir="$(mktemp -d)"
python3 -m zipfile -e ~/devicetest-device-bridge-update.zip "$bridge_update_dir"
install -m 0644 "$bridge_update_dir/downloads/DeviceTestBridge.exe" downloads/DeviceTestBridge.exe
rm -rf "$bridge_update_dir"
```

服务按请求读取独立设备桥文件，无需重启。用户重新从 `/downloads/DeviceTestBridge.exe` 下载即可升级。前后端日常更新无需重复上传设备桥。

## 重启

```bash
cd /www/websites/DeviceTest
bash start_server.sh restart
bash start_server.sh status
curl --fail http://127.0.0.1:8766/health
```

## 回滚

日常更新失败时，用更新前输出的 `backup_dir` 恢复程序文件。正常程序回滚不恢复 `config/server.toml`、`data/` 或 MySQL：

```bash
cd /www/websites/DeviceTest
bash start_server.sh stop
cp "$backup_dir"/devicetest-server.pyz "$backup_dir"/devicetest-web.zip .
cp "$backup_dir"/start_server.sh "$backup_dir"/requirements-cloud.txt .
.venv-cloud/bin/python -m pip install -r requirements-cloud.txt
bash start_server.sh start
curl --fail http://127.0.0.1:8766/health
```

设备桥回滚无需重启服务：

```bash
install -m 0644 "$bridge_backup" /www/websites/DeviceTest/downloads/DeviceTestBridge.exe
```

只有数据库或持久数据确实发生不兼容变更时，才停止服务并成套恢复 `server.toml`、`data.tgz` 和 `device_test.sql`；恢复前先保留故障现场副本，避免覆盖较新的业务数据。
