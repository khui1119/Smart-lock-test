# 云端平台与 Windows 执行端部署

本版本支持多人访问同一个 HTTP 地址，每个账号绑定自己的 Windows 执行端。MQTT、BLE、蓝牙串口和性能测试在对应 Windows 电脑执行。机械臂入口、全流程方案、物理用例和接口已删除；普通协议开关锁、权限、配置、固件传输及 BLE/MQTT 一致性保留。

## 运行方式

```text
Windows 浏览器 → http://云服务器IP:8080 → 账号对应的请求队列
                                             ↑ 主动轮询、上传结果
                                    各自的 Windows 执行端
                                             ↓
                                       本机设备与 MQTT
```

每个账号同时绑定一个执行端，不需要给个人电脑开放入站端口。执行端只连接指定云服务，其本地 HTTP 服务监听随机回环端口，并使用临时令牌认证。云服务不导入设备运行模块，也不需要蓝牙、Mosquitto 或 Windows 依赖。

第一版复用现有网页的测试编排：测试期间需要保持网页和执行端运行。关闭网页不会把整批测试转成云端后台计划；已发出的请求仍可能执行。刷新页面不能恢复完整协议批次。云端“最近请求”保存请求状态，完整报告在页面点击导出后上传。型号配置和自定义用例暂时各执行端独立维护。

## 生成部署包

在源码目录执行：

```powershell
python scripts/build_cloud_packages.py
```

生成 `dist/cloud-deployment-时间戳/`：

- `smartlock-cloud.zip`：云服务、网页、Dockerfile 和部署说明。
- `smartlock-windows-executor.zip`：Windows 源码执行端及安全默认配置，不含 Python 解释器。

包中不包含本机配置、账号数据库、执行端令牌、历史报告、日志、浏览器配置或固件文件。两端请使用同一批次构建的包。

## CentOS 7 云服务器

CentOS 7 已停止维护。下面使用服务器上**已安装并能正常运行的 Docker**承载 Python 3.12，避免依赖系统 Python 2.7。旧内核、旧 Docker 与当前镜像的兼容性必须在目标服务器验证；本地检查不代表已经通过 CentOS 验收。若 Docker 镜像不能运行，优先升级服务器系统，不替换 CentOS 的系统 Python。

上传 `smartlock-cloud.zip`，解压到 `/opt/smartlock-cloud`。以下命令在解压后的目录执行：

```bash
cd /opt/smartlock-cloud
docker version
docker build -f deploy/Dockerfile -t smartlock-cloud:1 .
sudo install -d -o 10001 -g 10001 /opt/smartlock-data
docker run -d --name smartlock-cloud --restart unless-stopped \
  -p 8080:8080 \
  -v /opt/smartlock-data:/data:Z \
  smartlock-cloud:1
curl --fail http://127.0.0.1:8080/health
```

`/health` 应返回 `{"ok":true,"version":1}`（空格可不同）。只对专用数据目录使用 SELinux 的 `:Z` 标记，不要挂载系统目录。

云安全组放行 TCP 8080，来源设置为实际使用者的办公网络。主机防火墙也需匹配放行。HTTP 按需求保留，但不加密登录和测试数据；用于可信测试网络或已有 VPN 环境。不要开放云端数据库目录，也无需开放执行端随机本地端口。

管理员为每位测试人员分别创建账号，密码通过交互输入，不放入命令行：

```bash
docker exec -it smartlock-cloud python cloud_server.py --data-dir /data --create-user alice
docker exec -it smartlock-cloud python cloud_server.py --data-dir /data --create-user bob
```

浏览器访问 `http://云服务器IP:8080`，使用各自账号登录。默认没有管理员账号或通用密码，也不提供开放注册。

如果需要使用现有 Nginx，把容器端口映射改为 `-p 127.0.0.1:18080:8080`，参考 `deploy/nginx.conf` 让 Nginx 监听 8080；不能同时让两者占用主机 8080。Nginx 配置检查成功后再重载。长轮询、固件传输需要保留示例中的请求大小和超时配置。

已有 Python 3.11/3.12 的服务器也可直接运行（云端无第三方 Python 依赖）：

```bash
python3.12 cloud_server.py --data-dir /opt/smartlock-data --create-user alice
python3.12 cloud_server.py --host 0.0.0.0 --port 8080 --data-dir /opt/smartlock-data
```

直接运行模式需要用服务器现有的进程管理工具保持服务常驻。

## 每个人的 Windows 电脑

1. 安装 Python 3.12 64 位，解压执行端包到可写目录，例如 `C:\SmartLockExecutor`。
2. 首次在这个目录的 PowerShell 执行：

```powershell
py -3.12 -m venv .venv-executor
.\.venv-executor\Scripts\python.exe -m pip install -r requirements-executor.txt
```

3. 双击 `启动云端执行器.cmd`，填写完整云端地址，例如 `http://203.0.113.10:8080`（这里是示例 IP）。
4. 在云端网页登录，点击“生成配对码”，把 5 分钟有效的一次性配对码输入执行端。
5. 网页显示自己的电脑名称和“在线”后，点击“进入测试平台”。
6. 在 MQTT 页面配置 Windows 能访问的测试 Broker；BLE 使用这台 Windows 的蓝牙适配器。云端 IP 不会自动成为 MQTT Broker。

后续只需双击执行端，绑定凭据在本机保存。不要复制 `runtime_data/executor` 给别人。Windows 用户目录权限应限制其他非授权用户读取执行端数据。可以通过参数指定独立可写目录：

```powershell
.\.venv-executor\Scripts\python.exe windows_executor.py --cloud http://服务器IP:8080 --data-dir C:\SmartLockData
```

更换账号、电脑或云地址时，先关闭旧执行端，等待约 45 秒变为离线，再在新账号生成配对码并执行：

```powershell
.\.venv-executor\Scripts\python.exe windows_executor.py --pair
```

配对到新执行端会废止旧令牌。不要在运行测试时复制凭据或启动多个执行端控制同一套硬件。启动程序会阻止同一数据目录重复运行，云端也拒绝同一令牌的两个在线进程。

BLE/MQTT 一致性、WiFi 测试及 ESP32 性能功能继续通过同一执行端运行。iperf2、ESP32 固件和驱动仍需在 Windows 上按原功能要求配置；它们不由云服务器提供。

## 断线、报告与隔离

- 登录 Cookie 为 HttpOnly、SameSite=Strict，账号与执行端令牌分别校验。会话有效期 12 小时。
- 每个测试页面固定绑定登录账号、执行端及本次执行端进程。账号切换、重新配对、执行端重启后，旧页面请求被拒绝，需要从管理页重新进入。
- 云端请求只领取一次。执行端断线时，未领取请求标为“未发送”，已领取请求标为“结果未知”；不会重新投递设备操作。只读协议查询原有的有限回查重试仍保留。
- 执行端恢复连接只重试结果上传，不重新执行已领取请求。超过上传重试窗口，报告保留在本机；用户应核实设备状态，不能把超时当成设备未执行。
- 报告在执行端生成，再上传到云端各账号独立目录。导出成功后，即使执行端离线仍可从管理页下载。报告 HTML 使用浏览器沙箱，不能访问登录会话。
- 云端 SQLite 仅保存账号密码哈希、执行端令牌哈希和最近请求元数据，不保存配对码明文或协议请求体。请求体在转发时暂存内存。报告本身可能包含测试业务数据，应按实验室权限管理。
- 执行端数据按绑定身份分目录，浏览器参数与资源缓存按账号和执行端隔离。不同用户访问同一公网 MQTT Broker 时，仍应选用各自的测试设备 UUID。

## 运维和验收

云端数据在 `/opt/smartlock-data`，包括账号、绑定关系和报告。停止容器后备份整个目录，可避免 SQLite WAL 正在写入时备份不完整。镜像更新前保留旧镜像和数据备份；重启会使在途请求状态未知，不会重发。

```bash
docker logs --tail 50 smartlock-cloud
docker stop smartlock-cloud
```

第一次部署先检查：两位用户分别登录、配对不同电脑，确认电脑名称和用例列表；用合成数据导出报告，并验证另一账号不能访问该报告 URL。关闭其中一个执行端，确认只影响该用户。最后再由测试人员明确选定设备，进行实际 MQTT/BLE 联调。

开发离线检查：

```powershell
python -m pytest -q -m "not integration"
.\scripts\check_quality.ps1
```

离线测试不会证明真实蓝牙适配器、MQTT Broker、CentOS 网络和 Docker 环境已经可用。
