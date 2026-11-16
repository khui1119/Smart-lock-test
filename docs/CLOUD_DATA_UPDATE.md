# 本机数据随服务器程序更新

此包包含新版程序、网页、Windows 设备桥和本机全部型号/协议/用例快照。生成用例、审核记录、危险标记、配置补充依据及内置用例编辑草稿导入 admin；型号、协议为云端公共数据。回收站状态也保留。包含业务数据，请通过受控文件传输上传，不要放在公开下载目录。

不迁移本机连接账号密码、浏览器偏好、图片、升级文件、测试报告或服务器账号。不会改服务器登录密码、数据库配置和 master.key，也不会向真实设备发送指令。

## 上传和更新

1. 将 devicetest-update-with-data.zip 上传到服务器用户主目录 `~/`。
2. 确认没有测试正在运行，使用原服务所属用户登录服务器，执行：

```bash
update_dir="$HOME/DeviceTest-update-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$update_dir"
python3 -m zipfile -e ~/devicetest-update-with-data.zip "$update_dir"
bash "$update_dir/update_server.sh" /www/websites/DeviceTest admin
```

如果实际安装目录不同，替换 `/www/websites/DeviceTest`。脚本使用该目录的 `.venv-cloud/bin/python` 和现有 `config/server.toml`；不创建管理员，不重新初始化数据库。Python 需 3.11+。需要安装依赖时使用服务器现有 pip 网络或镜像设置。

脚本依次校验包、安装依赖、预览数据差异、停服务、备份旧程序、覆盖程序和设备桥、事务导入数据、启动服务、检查健康状态。服务器独有的型号和用例保留；同 ID 的可编辑条目以本机快照为准；同一已发布协议版本内容不同则停止，不覆盖历史版本。其他账号的个人用例、连接配置和报告不修改。公共型号绑定更新会按新版本影响各账号的执行版本校验。

出现任何错误先保留终端输出，不反复运行后续命令。协议版本冲突发生在停服务之前；导入数据库出错会整批回滚。备份路径会在终端显示：程序在安装目录的 `update-backups/时间/`，数据在实际 storage.data_dir 下的 `import-backups/时间/documents.json`。该文件包含受原 master.key 保护的原文档索引；原密钥和已有 documents/ 文件必须保留。原服务器完整数据库与数据目录的常规备份也应继续保留。

## 检查与重新连接

```bash
cd /www/websites/DeviceTest
bash start_server.sh status
curl --fail http://127.0.0.1:8766/health
```

健康检查端口以 server.toml 为准，更新脚本会自动读取。网页登录 admin，按 Ctrl+F5，检查型号与协议管理及用例管理中的 VF105。原已审核用例保留审核；原待审核用例仍需审核。随后关闭旧设备桥，从平台下载并运行新版设备桥，再点击“连接本机设备”。

## 单独重启

```bash
cd /www/websites/DeviceTest
bash start_server.sh restart
bash start_server.sh status
```

无法启动时查看 `tail -n 100 data/cloud.log`，不要重新创建账号、删除数据库或替换 master.key。

## 仅预览数据

```bash
/www/websites/DeviceTest/.venv-cloud/bin/python "$update_dir/import_model_data.py" \
  --config /www/websites/DeviceTest/config/server.toml \
  --data "$update_dir/model-data.json" --account admin
```

此命令不写入型号和用例。重复导入相同快照不会重复新增用例。
