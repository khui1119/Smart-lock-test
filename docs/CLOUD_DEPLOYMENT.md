# DeviceTest 设备测试平台部署与更新手册

本文按当前生产环境编写：CentOS 7、Python 3.11.7、MySQL 5.7，应用目录 `/www/websites/DeviceTest`，HTTP 端口 `8766`。平台直接使用 Python 运行，不需要 Docker。当前账号对 `/www/websites` 没有直接写权限时，只在创建目录、解压更新和调整目录归属时使用 `sudo`；服务本身使用普通 SSH 用户运行。

账号、公共型号、公共/个人自定义用例、个人连接配置和请求结果以云端为准。每个人的 Windows 执行端负责实际 MQTT/BLE 通信，主动连接云端，无需开放个人电脑的入站端口。

## 数据和权限

- MySQL：账号密码哈希、admin/user 角色、执行端绑定、最近请求元数据，以及加密的配置、用例、型号、请求快照与结果索引。
- 云端数据目录：报告、加密资源文件、大型加密请求/结果文档和 `master.key`。大型文档单独保存，避免超过 MySQL 5.7 默认数据包大小。
- Windows：执行端身份凭据、当前运行状态、云端型号快照缓存和本机生成的报告副本（包括待上传结果）。Windows 中的旧配置与用例不会自动覆盖云端。
- 浏览器：云端配置的内存副本；修改后自动保存到云端。会话 ID 等运行状态仍使用浏览器会话缓存。配置保存失败会提示，不能把页面内存中的值视为已经持久化。
- 管理员维护公共型号、公共自定义用例与账号，并能查看各用户配置索引、请求记录和报告。普通用户只访问自己的配置、个人用例和测试记录；公共用例所有人可见。
- 内置协议定义随云端版本发布；自定义公共用例与型号修改存入数据库。个人用例默认不共享，管理员可审核后发布到公共库。

当前仍复用网页的协议批次编排：**完整批次测试期间保持网页和执行端运行**。本次完成数据集中化，不等于已经实现整批任务脱离浏览器运行。单次请求的结果会自动保存；完整汇总报告在页面点击导出后上传。Windows 源码包仍需要 Python，尚不是免安装 Python 的 EXE 包。

## 1. 首次上传云端包

在 Windows PowerShell 中把实际路径、私钥、用户名和服务器公网 IP 替换后执行：

```powershell
scp -i "C:\密钥目录\私钥文件" "E:\部署包目录\smartlock-cloud.zip" 用户名@服务器公网IP:~/
```

私钥有口令时，按提示输入私钥口令；输入过程不显示字符。SSH 不是默认 22 端口时增加 `-P SSH端口`。上传目标 `~/` 是服务器当前登录用户的主目录。

在服务器执行：

```bash
sudo mkdir -p /www/websites/DeviceTest
sudo python3 -m zipfile -e ~/smartlock-cloud.zip /www/websites/DeviceTest
sudo chown -R "$(id -un):$(id -gn)" /www/websites/DeviceTest
cd /www/websites/DeviceTest
python3 --version
```

应为 Python 3.11 或更新版本。不要替换 CentOS 的系统 Python。以下命令全部以普通 SSH 用户运行。

## 2. 安装云端依赖（首次需要）

推荐使用独立虚拟环境：

```bash
python3 -m venv .venv-cloud
.venv-cloud/bin/python -m pip install -r requirements-cloud.txt
```

云端依赖 PyMySQL 和 PyCryptodome，不安装 BLE 或串口依赖。启动脚本优先使用 `.venv-cloud/bin/python`；也可以通过 `PYTHON` 环境变量指定已有 Python。

先检查 Python 是否包含 SSL：

```bash
python3 -c "import ssl; print(ssl.OPENSSL_VERSION)"
```

如果出现 `No module named '_ssl'` 或 pip 提示 `SSL module is not available`，不要反复重试在线安装。在 Windows 项目目录下载适用于 Linux x86_64/Python 3.11 的离线包：

```powershell
New-Item -ItemType Directory -Force cloud-wheels
py -m pip download --platform manylinux2014_x86_64 --python-version 311 --implementation cp --only-binary=:all: -r requirements-cloud.txt -d cloud-wheels
Compress-Archive -Path ".\cloud-wheels\*" -DestinationPath ".\cloud-wheels.zip" -Force
scp -i "C:\密钥目录\私钥文件" ".\cloud-wheels.zip" 用户名@服务器公网IP:~/
```

服务器离线安装：

```bash
cd /www/websites/DeviceTest
sudo python3 -m zipfile -e ~/cloud-wheels.zip /www/websites/DeviceTest/cloud-wheels
sudo chown -R "$(id -un):$(id -gn)" cloud-wheels
.venv-cloud/bin/python -m pip install --no-index --find-links cloud-wheels -r requirements-cloud.txt
.venv-cloud/bin/python -c "import pymysql; from Crypto.Cipher import AES; print('依赖安装成功')"
```

## 3. 准备 MySQL 数据库

让数据库管理员创建专用数据库和账号。以下为 **MySQL 5.7** 示例，在数据库管理终端执行；请自行替换密码，不要提交到仓库或聊天中：

```sql
CREATE DATABASE device_test CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE USER 'device_test_app'@'127.0.0.1' IDENTIFIED BY '请替换为数据库专用密码';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX
ON device_test.* TO 'device_test_app'@'127.0.0.1';
FLUSH PRIVILEGES;
```

平台首次连接会创建 `users`、`agents`、`history`、`cloud_documents` 四张表。数据库必须事先存在。不要将平台指向已有业务数据库，也不要使用 MySQL root 账号。仅云端服务访问 MySQL；无需向测试人员开放 3306。

## 4. 填写配置文件

```bash
cp config/server.example.toml config/server.toml
chmod 600 config/server.toml
```

编辑 `config/server.toml`：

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
password = "在服务器上填写数据库专用密码"

[storage]
data_dir = "../data"
```

`data_dir` 相对于配置文件所在目录解析；此例实际为 `/www/websites/DeviceTest/data`。首次检查数据库或启动服务时会自动创建，也可以提前执行 `mkdir -p data && chmod 700 data`。`server.port` 是网页端口，`database.port` 是数据库端口，两者无关。

配置不会热更新，修改后需要重启服务。真实 `server.toml` 不进入 Git 或生成的部署包。HTTP 不加密登录和设备数据，请按实际测试网络配置来源限制或 VPN；HTTP 下不要启用 `secure_cookies`。切换 HTTPS 后可启用此选项。

验证配置和数据库：

```bash
bash start_server.sh --check-config
bash start_server.sh --check-db
```

前者仅检查格式；后者连接数据库并初始化表结构。失败会停止，不会自动改用 SQLite。

## 5. 创建平台管理员

```bash
bash start_server.sh --create-user admin --role admin
```

按提示输入非空的平台登录密码，长度不受限制，与 MySQL 密码分开。后续可以在管理网页创建测试人员账号，也可以执行：

```bash
bash start_server.sh --create-user alice --role user
```

密码通过终端隐藏输入，不写在命令行中。

## 6. 运行启动文件

```bash
bash start_server.sh
```

显示“云端服务已启动”后，服务已开始监听配置中的端口。默认前台运行，按 Ctrl+C 停止；同一服务只运行一个实例。

首次建议以前台方式确认无错误，然后按 `Ctrl+C` 停止。正式后台运行时执行：

```bash
cd /www/websites/DeviceTest
mkdir -p data
nohup bash start_server.sh > data/cloud.log 2>&1 < /dev/null &
echo $! > data/cloud.pid
```

不要重复启动。查看进程、日志和健康接口：

```bash
ps -p "$(cat data/cloud.pid)" -o pid,cmd
tail -n 50 data/cloud.log
curl --fail http://127.0.0.1:8766/health
```

健康接口应返回 `{"ok":true,"version":3}`，空格可能不同。这里检查 HTTP 服务；数据库状态使用 `--check-db` 单独检查。`nohup` 不提供开机自启，需由管理员配置现有进程管理工具或用户服务。

随机测试密码版本要求云端与 Windows 执行器同步更新，并重启服务、刷新网页。每轮内置 MQTT/BLE 密码测试生成一组随机 6 位数字，关联步骤共用本轮密码，实际值随当前用户的请求与结果保存。自定义密码、MQTT 登录密码及 BLE 认证密钥不变。直接调用 BLE 构造接口时，返回的 `testPasswords` 应原样传给执行及关联查询请求；网页会自动处理。

确认监听所有网卡，而不是只监听本机：

```bash
ss -lnt | grep 8766
```

应看到 `0.0.0.0:8766`。直接 Python 模式没有 Docker 端口映射；MySQL 仍只使用 `127.0.0.1:3306`。

如果使用现有 Nginx，可参考 `deploy/nginx.conf`，将 Python 监听改成 `127.0.0.1:18080`。主机 HTTP 端口由 Nginx 提供，不能让二者占用同一个端口。保留示例中的长请求超时和请求大小设置。

## 7. 防火墙、安全组和浏览器访问（首次需要）

如果 CentOS 的 firewalld 正在运行，执行：

```bash
sudo firewall-cmd --state
sudo firewall-cmd --permanent --add-port=8766/tcp
sudo firewall-cmd --reload
sudo firewall-cmd --list-ports
```

`--permanent` 规则会在重启后保留，因此正常只需执行一次。修改 HTTP 端口、重装系统或防火墙规则被重置后，才需要重新配置。`firewall-cmd --state` 显示未运行时，不需要启动它来完成本部署，应检查服务器实际采用的防火墙方案。

同时在云服务器厂商控制台的安全组增加 TCP `8766` 入站规则。建议来源限制为公司或测试网络的公网 IP；临时排查可短时使用 `0.0.0.0/0`，确认后再收紧。MySQL `3306` 不需要对公网开放。

在 Windows PowerShell 检查端口：

```powershell
Test-NetConnection 服务器公网IP -Port 8766
```

`TcpTestSucceeded` 为 `True` 后，用浏览器明确访问 `http://服务器公网IP:8766`，不要写成 HTTPS。

## 8. 日常查看、停止和重启服务

所有命令都在服务器执行：

```bash
cd /www/websites/DeviceTest
```

查看状态：

```bash
ps -p "$(cat data/cloud.pid)" -o pid,cmd
curl --fail http://127.0.0.1:8766/health
tail -n 100 data/cloud.log
```

正常停止：

```bash
kill "$(cat data/cloud.pid)"
rm -f data/cloud.pid
```

停止后重新启动：

```bash
nohup bash start_server.sh > data/cloud.log 2>&1 < /dev/null &
echo $! > data/cloud.pid
curl --fail http://127.0.0.1:8766/health
```

配置文件不会热更新；修改 `config/server.toml` 后必须重启。若 PID 文件不存在，先用 `pgrep -af cloud_server.py` 查到本项目进程并核对命令路径，再对准确 PID 执行 `kill PID`，不要使用宽泛的 `killall python`。`nohup` 不提供开机自启；需要开机自启时由服务器管理员配置现有进程管理工具。

## 9. 后续版本更新上传与发布

更新不需要重新建库、创建已有账号或重复开放相同端口。云端和 Windows 执行端协议版本变化时，必须使用同一批次生成的两个压缩包。

1. 在 Windows PowerShell 上传新版云端包：

```powershell
scp -i "C:\密钥目录\私钥文件" "E:\新版部署包目录\smartlock-cloud.zip" 用户名@服务器公网IP:~/
```

2. 确认当前没有正在执行的测试，在服务器停止服务：

```bash
cd /www/websites/DeviceTest
kill "$(cat data/cloud.pid)"
rm -f data/cloud.pid
```

3. 备份配置、数据目录和 MySQL。数据库命令会安全地提示密码：

```bash
backup_dir="$HOME/DeviceTest-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir"
cp config/server.toml "$backup_dir/server.toml"
tar -czf "$backup_dir/data.tgz" data
mysqldump --single-transaction --skip-lock-tables --protocol=TCP -h 127.0.0.1 -P 3306 -u device_test_app -p device_test > "$backup_dir/device_test.sql"
```

数据库与 `data/master.key` 必须属于同一次备份。不要把密码写在 `mysqldump` 命令中。

4. 解压新版并恢复目录归属。部署包不包含真实 `config/server.toml` 和 `data`，所以不会覆盖它们：

```bash
sudo python3 -m zipfile -e ~/smartlock-cloud.zip /www/websites/DeviceTest
sudo chown -R "$(id -un):$(id -gn)" /www/websites/DeviceTest
cd /www/websites/DeviceTest
```

5. 安装可能新增的依赖。服务器 Python 没有 SSL 时，重新生成并上传同一版本的 `cloud-wheels.zip`，然后执行离线安装：

```bash
.venv-cloud/bin/python -m pip install --no-index --find-links cloud-wheels -r requirements-cloud.txt
```

6. 检查并启动新版：

```bash
bash start_server.sh --check-config
bash start_server.sh --check-db
nohup bash start_server.sh > data/cloud.log 2>&1 < /dev/null &
echo $! > data/cloud.pid
curl --fail http://127.0.0.1:8766/health
tail -n 50 data/cloud.log
```

7. 浏览器按 `Ctrl+F5` 强制刷新。如果本次同时提供新版 `smartlock-windows-executor.zip`，停止旧执行端后覆盖或解压到新目录，重新安装其 requirements，再启动；执行端协议版本不匹配时云端会拒绝连接，不要混用不同批次。

更新失败时先停止服务，保留失败日志，不要反复启动。根据报错恢复备份的 `server.toml`、`data` 和 MySQL；`master.key` 与数据库必须成套恢复。

## 10. 每个人的 Windows 执行端

1. 安装 Python 3.12 64 位，将同一批次的 `smartlock-windows-executor.zip` 解压到可写目录。
2. 首次在执行端目录运行：

```powershell
py -3.12 -m venv .venv-executor
.\.venv-executor\Scripts\python.exe -m pip install -r requirements-executor.txt
```

3. 双击 `启动云端执行器.cmd`，输入 `http://服务器公网IP:8766`。
4. 登录自己的云端账号，生成配对码，输入执行端。配对码有效期 5 分钟且仅能使用一次。
5. 确认网页显示自己的电脑在线，进入测试平台。MQTT 地址填 Windows 实际能访问的 Broker；BLE 使用 Windows 蓝牙适配器。

更换电脑前先关闭旧执行端，等待约 45 秒离线后重新配对。配置按账号保存，重新配对不会丢失个人云端配置。不要复制执行端令牌给其他用户。`--pair` 可以重新配对；`--cloud` 与 `--data-dir` 可指定服务器和本机缓存目录。

当前云端与执行端协议版本为 3，两端必须一起更新。执行端用云端下发的型号快照更新本机执行缓存；请在停止测试后修改公共型号，再开始新的测试批次。

## 11. 公共用例与个人数据

管理员在管理页“维护公共自定义用例”选择 MQTT 或 BLE，加载当前版本，编辑/粘贴用例 JSON 后发布。JSON 为 `{"cases": [...], "hiddenCaseIds": [...]}`，用例格式沿用平台自定义用例格式。公共 ID 仍是 `custom.mqtt.*` 或 `custom.ble.*`。发布有版本校验，避免覆盖其他管理员的修改。

测试人员在原 MQTT/BLE 页面维护个人自定义用例。公共用例不会保存成个人副本；个人配置与用例保存也有版本冲突提示。资源上传成功后存到云端，每个账号资源总量最多 100 MiB；只有浏览器内存载入但上传失败的资源不能当作云端已保存。

原先 Windows 上的型号、自定义用例和浏览器连接配置不会未经核对自动迁入公共库。管理员可以从原数据导出相应 JSON，审核后导入公共用例；个人连接参数需要在云端页面重新填写一次。

## 12. 旧 SQLite 账号迁移

如果旧版平台已经创建过账号，先停止旧平台，备份完整旧数据目录；目标 MySQL 数据库中四张表必须为空，然后运行：

```bash
bash start_server.sh --migrate-sqlite /原数据目录/hub.sqlite3
```

迁移只读源 SQLite，保留账号 ID、密码哈希、执行端绑定和历史元数据。迁移失败会回滚，不清空目标。旧账号默认是测试人员；迁移后创建一个不重名的管理员账号。再将旧 `reports` 目录复制到新数据目录，保持内部用户编号不变。

这条命令只面向旧版账号库。已含本版加密业务文档的库会拒绝此旧版迁移，避免漏迁密钥或文件。

## 13. 备份与当前边界

数据库与云端数据目录必须一起备份，建议先停止平台再备份。`data/master.key` 用于 AES-256-GCM 加密连接配置和其他业务文档；丢失后无法恢复加密内容。不能只备份 MySQL，也不能给旧数据库生成新密钥替代。

请求在领取前先保存快照，执行结果自动保存；数据库写入失败时，不将新请求放入可领取队列。已领取的设备请求只发送一次，断线后标为结果未知，不自动重发。结果上传可重试。云端重启会将旧在途请求标为未知/未发送，不恢复设备操作。

MySQL 适配按 5.7 支持的 SQL 编写，本机临时 MySQL 9.3 用于驱动与真实数据库测试，不能替代目标 5.7、CentOS、防火墙和实际门锁验收。本轮所有设备测试均离线。

## 开发与打包

```powershell
python -m pytest -q
.\scripts\check_quality.ps1
python scripts/build_cloud_packages.py
```

生成的云端包包含启动脚本、配置样例、依赖列表及说明。两端部署包不包含真实配置、数据库、密钥、令牌、历史报告或固件文件。

Docker 仍为可选方式：构建 `deploy/Dockerfile` 后，需显式只读挂载实际 `server.toml` 到 `/app/config/server.toml`，并把配置的 `data_dir` 设为 `/data` 后挂载数据目录；容器访问主机 MySQL 的地址需按实际容器网络设置。当前推荐直接 Python 启动，不需要配置 Docker。
