"""Validated server configuration. Relative paths resolve beside the TOML file."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class CloudSettings:
    host: str = "127.0.0.1"
    port: int = 8080
    database: str = "mysql"
    storage: Path = Path("runtime_data/cloud")
    mysql: dict = field(default_factory=dict, repr=False)
    secure_cookies: bool = False


def load_settings(path: str | Path) -> CloudSettings:
    path = Path(path).expanduser().resolve()
    try:
        with path.open("rb") as stream:
            raw = tomllib.load(stream)
    except tomllib.TOMLDecodeError:
        raise ValueError("TOML 格式错误，请检查配置文件；配置内容不会写入日志") from None
    sections = {}
    for name in ("server", "database", "storage"):
        section = raw.get(name, {})
        if not isinstance(section, dict):
            raise ValueError(f"{name} 必须是配置表")
        sections[name] = section
    server, db, storage = (sections[name] for name in ("server", "database", "storage"))
    host, port = server.get("host", "127.0.0.1"), server.get("port", 8080)
    if not isinstance(host, str) or not host.strip() or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("server.host 或 server.port 无效")
    secure = server.get("secure_cookies", False)
    if type(secure) is not bool:
        raise ValueError("server.secure_cookies 必须为 true 或 false")
    engine = db.get("engine", "mysql")
    if engine not in {"mysql", "sqlite"}:
        raise ValueError("database.engine 必须为 mysql 或 sqlite")
    data_dir = storage.get("data_dir", "../data")
    if not isinstance(data_dir, str) or not data_dir.strip():
        raise ValueError("storage.data_dir 必须是非空路径")
    directory = Path(data_dir).expanduser()
    if not directory.is_absolute():
        directory = (path.parent / directory).resolve()
    mysql = {}
    if engine == "mysql":
        for name in ("host", "name", "user", "password"):
            value = db.get(name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"database.{name} 必须填写")
            mysql[name] = value
        mysql["port"] = db.get("port", 3306)
        if type(mysql["port"]) is not int or not 1 <= mysql["port"] <= 65535:
            raise ValueError("database.port 无效")
        if mysql["password"] == "CHANGE_ME":
            raise ValueError("请填写实际的 database.password")
    return CloudSettings(host, port, engine, directory, mysql, secure)
