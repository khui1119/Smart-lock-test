# 云端 MySQL 与 Windows 执行端部署

本版推荐在已有 Python 3.11.7、MySQL 5.7 的服务器直接运行，不需要 Docker 或 sudo。账号、公共型号、公共/个人自定义用例、个人连接配置和请求结果以云端为准。每个人的 Windows 执行端负责实际 MQTT/BLE 通信，主动连接云端，无需开放个人电脑的入站端口。

## 数据和权限

- MySQL：账号密码哈希、admin/user 角色、执行端绑定、最近请求元数据，以及加密的配置、用例、型号、请求快照与结果索引。
- 云端数据目录：报告、加密资源文件、大型加密请求/结果文档和 `master.key`。大型文档单独保存，避免超过 MySQL 5.7 默认数据包大小。
- Windows：执行端身份凭据、当前运行状态、云端型号快照缓存和本机生成的报告副本（包括待上传结果）。Windows 中的旧配置与用例不会自动覆盖云端。
- 浏览器：云端配置的内存副本；修改后自动保存到云端。会话 ID 等运行状态仍使用浏览器会话缓存。配置保存失败会提示，不能把页面内存中的值视为已经持久化。
- 管理员维护公共型号、公共自定义用例与账号，并能查看各用户配置索引、请求记录和报告。普通用户只访问自己的配置、个人用例和测试记录；公共用例所有人可见。
- 内置协议定义随云端版本发布；自定义公共用例与型号修改存入数据库。个人用例默认不共享，管理员可审核后发布到公共库。

当前仍复用网页的协议批次编排：**完整批次测试期间保持网页和执行端运行**。本次完成数据集中化，不等于已经实现整批任务脱离浏览器运行。单次请求的结果会自动保存；完整汇总报告在页面点击导出后上传。Windows 源码包仍需要 Python，尚不是免安装 Python 的 EXE 包。

## 1. 上传云端包

将 `smartlock-cloud.zip` 上传至服务器当前用户主目录，执行：

```bash
mkdir -p ~/smartlock-cloud
python3 -m zipfile -e ~/smartlock-cloud.zip ~/smartlock-cloud
cd ~/smartlock-cloud
python3 --version
```

应为 Python 3.11 或更新版本。不要替换 CentOS 的系统 Python。以下命令全部以普通 SSH 用户运行。

## 2. 安装云端依赖（首次需要）

推荐使用独立虚拟环境：

```bash
python3 -m venv .venv-cloud
.venv-cloud/bin/python -m pip install -r requirements-cloud.txt
```

云端依赖 PyMySQL 和 PyCryptodome，不安装 BLE 或串口依赖。启动脚本优先使用 `.venv-cloud/bin/python`；也可以通过 `PYTHON` 环境变量指定已有 Python。服务器不能访问包源时，需要提前准备匹配 Linux/Python 3.11 的离线 wheel 包，由管理员协助安装。

## 3. 准备 MySQL 数据库

让数据库管理员创建专用数据库和账号。以下为 **MySQL 5.7** 示例，在数据库管理终端执行；请自行替换密码，不要提交到仓库或聊天中：

```sql
CREATE DATABASE smartlock_test CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE USER 'smartlock_app'@'127.0.0.1' IDENTIFIED BY '请替换为数据库专用密码';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX
ON smartlock_test.* TO 'smartlock_app'@'127.0.0.1';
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
port = 8080
secure_cookies = false

[database]
engine = "mysql"
host = "127.0.0.1"
port = 3306
name = "smartlock_test"
user = "smartlock_app"
password = "在服务器上填写数据库专用密码"

[storage]
data_dir = "../data"
```

`data_dir` 相对于配置文件所在目录解析；此例为 `~/smartlock-cloud/data`，不会随启动终端的当前目录改变。`server.port` 是网页端口，`database.port` 是数据库端口，两者无关。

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

如果希望关闭 SSH 后仍运行，先退出前台服务，再执行：

```bash
mkdir -p data
nohup bash start_server.sh > data/cloud.log 2>&1 < /dev/null &
```

不要重复启动。查看日志和健康接口：

```bash
tail -n 50 data/cloud.log
curl --fail http://127.0.0.1:8080/health
```

健康接口应返回 `{"ok":true,"version":3}`，空格可能不同。这里检查 HTTP 服务；数据库状态使用 `--check-db` 单独检查。`nohup` 不提供开机自启，需由管理员配置现有进程管理工具或用户服务。

随机测试密码版本要求云端与 Windows 执行器同步更新，并重启服务、刷新网页。每轮内置 MQTT/BLE 密码测试生成一组随机 6 位数字，关联步骤共用本轮密码，实际值随当前用户的请求与结果保存。自定义密码、MQTT 登录密码及 BLE 认证密钥不变。直接调用 BLE 构造接口时，返回的 `testPasswords` 应原样传给执行及关联查询请求；网页会自动处理。

服务器安全组与防火墙放行 TCP 8080 后，浏览器访问 `http://服务器IP:8080`。直接 Python 模式没有 Docker 端口映射；修改配置端口后同步修改网络规则。MySQL 仍使用 `127.0.0.1:3306`。

如果使用现有 Nginx，可参考 `deploy/nginx.conf`，将 Python 监听改成 `127.0.0.1:18080`。主机 HTTP 端口由 Nginx 提供，不能让二者占用同一个端口。保留示例中的长请求超时和请求大小设置。

## 7. 每个人的 Windows 执行端

1. 安装 Python 3.12 64 位，将同一批次的 `smartlock-windows-executor.zip` 解压到可写目录。
2. 首次在执行端目录运行：

```powershell
py -3.12 -m venv .venv-executor
.\.venv-executor\Scripts\python.exe -m pip install -r requirements-executor.txt
```

3. 双击 `启动云端执行器.cmd`，输入 `http://服务器IP:8080`。
4. 登录自己的云端账号，生成配对码，输入执行端。配对码有效期 5 分钟且仅能使用一次。
5. 确认网页显示自己的电脑在线，进入测试平台。MQTT 地址填 Windows 实际能访问的 Broker；BLE 使用 Windows 蓝牙适配器。

更换电脑前先关闭旧执行端，等待约 45 秒离线后重新配对。配置按账号保存，重新配对不会丢失个人云端配置。不要复制执行端令牌给其他用户。`--pair` 可以重新配对；`--cloud` 与 `--data-dir` 可指定服务器和本机缓存目录。

云端与执行端协议版本已升级到 2，两端必须一起更新。执行端用云端下发的型号快照更新本机执行缓存；请在停止测试后修改公共型号，再开始新的测试批次。

## 8. 公共用例与个人数据

管理员在管理页“维护公共自定义用例”选择 MQTT 或 BLE，加载当前版本，编辑/粘贴用例 JSON 后发布。JSON 为 `{"cases": [...], "hiddenCaseIds": [...]}`，用例格式沿用平台自定义用例格式。公共 ID 仍是 `custom.mqtt.*` 或 `custom.ble.*`。发布有版本校验，避免覆盖其他管理员的修改。

测试人员在原 MQTT/BLE 页面维护个人自定义用例。公共用例不会保存成个人副本；个人配置与用例保存也有版本冲突提示。资源上传成功后存到云端，每个账号资源总量最多 100 MiB；只有浏览器内存载入但上传失败的资源不能当作云端已保存。

原先 Windows 上的型号、自定义用例和浏览器连接配置不会未经核对自动迁入公共库。管理员可以从原数据导出相应 JSON，审核后导入公共用例；个人连接参数需要在云端页面重新填写一次。

## 9. 旧 SQLite 账号迁移

如果旧版平台已经创建过账号，先停止旧平台，备份完整旧数据目录；目标 MySQL 数据库中四张表必须为空，然后运行：

```bash
bash start_server.sh --migrate-sqlite /原数据目录/hub.sqlite3
```

迁移只读源 SQLite，保留账号 ID、密码哈希、执行端绑定和历史元数据。迁移失败会回滚，不清空目标。旧账号默认是测试人员；迁移后创建一个不重名的管理员账号。再将旧 `reports` 目录复制到新数据目录，保持内部用户编号不变。

这条命令只面向旧版账号库。已含本版加密业务文档的库会拒绝此旧版迁移，避免漏迁密钥或文件。

## 10. 备份与当前边界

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
