"""Linux cloud entry point, with explicit MySQL configuration and offline SQLite mode."""
import argparse
import getpass
import zipfile
from pathlib import Path

from automation.cloud_settings import load_settings
from automation.cloud_database import connect_database, migrate_sqlite
from automation.cloud_hub import Hub, HubError, HubServer


def main():
    parser = argparse.ArgumentParser(description="智能锁云端管理服务")
    parser.add_argument("--config", type=Path, help="TOML 配置文件")
    parser.add_argument("--host", default="127.0.0.1", help="无配置文件的本地模式监听地址")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--data-dir", type=Path, default=Path("runtime_data/cloud"))
    parser.add_argument("--secure-cookies", action="store_true")
    parser.add_argument("--web-zip", type=Path, help="前端资源 ZIP；省略时使用源码 web/目录")
    parser.add_argument("--bridge-path", type=Path, help="独立设备桥安装包路径")
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument("--create-user", metavar="USERNAME")
    commands.add_argument("--check-config", action="store_true", help="检查配置格式，不连接数据库")
    commands.add_argument("--check-db", action="store_true", help="连接数据库并初始化表结构")
    commands.add_argument("--migrate-sqlite", type=Path, help="停止旧服务后将旧账号库迁入空数据库")
    parser.add_argument("--role", choices=("admin", "user"), default="user")
    args = parser.parse_args()
    settings = None
    if args.config:
        try:
            settings = load_settings(args.config)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        args.host, args.port, args.data_dir = settings.host, settings.port, settings.storage
        args.secure_cookies = settings.secure_cookies
    if args.check_config:
        if not settings:
            parser.error("--check-config 需要 --config")
        print("配置格式有效（尚未连接数据库）")
        return
    if args.migrate_sqlite or args.check_db:
        if not settings:
            parser.error("数据库检查或迁移需要 --config")
        db = None
        try:
            db = connect_database(args.data_dir, {"engine": settings.database, "mysql": settings.mysql})
            if args.migrate_sqlite:
                print(f"已迁移 {migrate_sqlite(args.migrate_sqlite, db)} 个账号；请保留原数据目录和报告备份")
            else:
                print("数据库连接与表结构检查通过")
        except ValueError as exc:
            parser.error(str(exc))
        except Exception:
            parser.error("数据库连接或迁移失败，请检查账号权限、数据库名称及网络；未切换到其他数据库")
        finally:
            if db:
                db.close()
        return
    hub = None
    server = None
    try:
        # Bind before startup recovery, so a duplicate launch cannot invalidate active jobs.
        hub = Hub(args.data_dir, recover=False, settings=settings)
        if args.create_user:
            password = getpass.getpass("登录密码: ")
            if password != getpass.getpass("再次输入: "):
                parser.error("两次密码不一致")
            hub.add_user(args.create_user, password, role=args.role)
            print("账号已创建")
            return
        web_zip = args.web_zip or (Path.cwd() / "devicetest-web.zip")
        if not web_zip.is_file():
            web_zip = Path(__file__).parent / "web"
        bridge = args.bridge_path or (Path.cwd() / "downloads" / "DeviceTestBridge.exe")
        server = HubServer((args.host, args.port), hub, web_zip, args.secure_cookies, bridge)
        hub.db.initialize(recover=True)
        print(f"云端服务已启动：端口 {server.server_port}；数据库 {hub.db.dialect}；数据目录 {hub.root}", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    except HubError as exc:
        parser.error(str(exc))
    except Exception:
        parser.error("服务启动或运行失败，请检查配置、数据库权限、数据目录密钥及端口占用；未切换数据库")
    finally:
        if server:
            server.server_close()
        if hub:
            hub.db.close()


if __name__ == "__main__":
    main()
