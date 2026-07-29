# 日志目录

```text
logs/
└─ service/
   ├─ service.log          # 当前面板服务日志，最大 10 MB
   ├─ service.log.1~5      # 自动轮转的历史日志
   └─ legacy/              # 整理前遗留的 stdout/stderr 日志
```

- `reports/` 保存 MQTT/BLE 测试报告，不属于运行日志。
- `test-results/` 和 `coverage_html/` 保存质量检查产物，不属于运行日志。
- 日志文件不提交 Git；目录说明和占位文件保留。
- 日志不得记录 MQTT 密码、BLE 认证秘钥或完整生产凭证。

