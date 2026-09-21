# DeviceTest 云服务器部署手册

适用环境：CentOS 7、Python 3.11、MySQL 5.7，部署目录 `/www/websites/DeviceTest`，HTTP 端口 `8766`。本方案直接运行 Python，不需要 Docker。

## 一、首次部署

### 1. 上传并解压

在 Windows PowerShell 执行，替换私钥、用户名和服务器 IP：

```powershell
scp -i "C:\密钥目录\私钥文件" "E:\部署包目录\smartlock-cloud.zip" 用户名@服务器公网IP:~/
```

私钥有口令时，按提示输入即可。然后登录服务器执行：

```bash
sudo mkdir -p /www/websites/DeviceTest
sudo python3 -m zipfile -e ~/smartlock-cloud.zip /www/websites/DeviceTest
sudo chown -R "$(id -un):$(id -gn)" /www/websites/DeviceTest
cd /www/websites/DeviceTest
```

### 2. 安装依赖

```bash
python3 -m venv .venv-cloud
.venv-cloud/bin/python -m pip install -r requirements-cloud.txt
```

如果服务器的 Python 缺少 SSL，使用已经上传的 `cloud-wheels.zip` 离线安装：

```bash
sudo python3 -m zipfile -e ~/cloud-wheels.zip /www/websites/DeviceTest/cloud-wheels
sudo chown -R "$(id -un):$(id -gn)" cloud-wheels
.venv-cloud/bin/python -m pip install --no-index --find-links cloud-wheels -r requirements-cloud.txt
```

### 3. 创建 MySQL 数据库

在 MySQL 管理终端执行，并把示例密码换成随机的数据库专用密码：

```sql
CREATE DATABASE device_test CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE USER 'device_test_app'@'127.0.0.1' IDENTIFIED BY '请替换为随机密码';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX
ON device_test.* TO 'device_test_app'@'127.0.0.1';
FLUSH PRIVILEGES;
```

无需向公网开放 MySQL 的 `3306` 端口。

### 4. 配置平台

```bash
cp config/server.example.toml config/server.toml
chmod 600 config/server.toml
vi config/server.toml
```

填写：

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
password = "刚才创建的数据库密码"

[storage]
data_dir = "../data"
```

`data` 目录会自动创建，用于报告、加密文件和平台主密钥。数据库和此目录必须一起备份。修改配置后需要重启服务。

### 5. 检查并创建管理员

```bash
bash start_server.sh --check-config
bash start_server.sh --check-db
bash start_server.sh --create-user admin --role admin
```

平台密码只要求非空，输入时不会显示，也不会写入命令历史。其他账号可在登录后的“用户管理”中创建。

### 6. 启动服务

先以前台方式确认能正常启动：

```bash
bash start_server.sh
```

按 `Ctrl+C` 停止，再转为后台运行：

```bash
nohup bash start_server.sh > data/cloud.log 2>&1 < /dev/null &
echo $! > data/cloud.pid
curl --fail http://127.0.0.1:8766/health
```

返回 `{"ok":true,"version":3}` 表示服务正常。

### 7. 开放访问端口

服务器 firewalld 正在运行时执行一次：

```bash
sudo firewall-cmd --permanent --add-port=8766/tcp
sudo firewall-cmd --reload
```

还要在云服务器控制台的安全组中放行 TCP `8766`。浏览器访问：

```text
http://服务器公网IP:8766
```

## 二、日常管理

查看状态和日志：

```bash
cd /www/websites/DeviceTest
ps -p "$(cat data/cloud.pid)" -o pid,cmd
tail -n 100 data/cloud.log
curl --fail http://127.0.0.1:8766/health
```

停止：

```bash
kill "$(cat data/cloud.pid)"
rm -f data/cloud.pid
```

重启：

```bash
kill "$(cat data/cloud.pid)"
rm -f data/cloud.pid
nohup bash start_server.sh > data/cloud.log 2>&1 < /dev/null &
echo $! > data/cloud.pid
```

## 三、上传新版

1. 在 Windows 上传新版 `smartlock-cloud.zip`，命令与首次上传相同。
2. 确认没有正在运行的测试，然后停止服务。
3. 备份 `config/server.toml`、整个 `data` 目录和 MySQL 数据库。
4. 将新版解压到原目录。部署包不会覆盖真实配置和 `data`。
5. 检查数据库并重新启动。

服务器命令：

```bash
cd /www/websites/DeviceTest
kill "$(cat data/cloud.pid)"
rm -f data/cloud.pid

backup_dir="$HOME/DeviceTest-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir"
cp config/server.toml "$backup_dir/server.toml"
tar -czf "$backup_dir/data.tgz" data
mysqldump --single-transaction --skip-lock-tables --protocol=TCP -h 127.0.0.1 -P 3306 -u device_test_app -p device_test > "$backup_dir/device_test.sql"

sudo python3 -m zipfile -e ~/smartlock-cloud.zip /www/websites/DeviceTest
sudo chown -R "$(id -un):$(id -gn)" /www/websites/DeviceTest
cd /www/websites/DeviceTest
bash start_server.sh --check-db
nohup bash start_server.sh > data/cloud.log 2>&1 < /dev/null &
echo $! > data/cloud.pid
curl --fail http://127.0.0.1:8766/health
```

更新后在浏览器按 `Ctrl+F5`。如果部署包同时包含新版 Windows 执行端，也要同步更新每台测试电脑，两端协议版本必须一致。

## 四、Windows 执行端为什么仍然需要

网页和账号数据已经在云端，但 BLE、串口和局域网设备连接发生在测试人员身边的 Windows 电脑上，远程 CentOS 服务器无法直接访问这些硬件。因此，每位测试人员运行设备测试时仍需启动自己的 Windows 执行端；只查看报告、管理账号和编辑云端数据时不需要启动。

首次使用：解压同版本 Windows 执行端包，安装其中的 `requirements-executor.txt`，双击 `启动云端执行器.cmd`，填写云端地址，并在平台右上角账号菜单生成配对码。个人电脑无需开放入站端口，执行端会主动连接云服务器。
