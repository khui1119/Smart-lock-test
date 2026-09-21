"""Linux cloud entry point; Python 3.11+ standard library only."""
import argparse
import getpass
from pathlib import Path

from automation.cloud_hub import Hub, HubError, HubServer


def main():
    parser = argparse.ArgumentParser(description="智能锁云端管理服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--data-dir", type=Path, default=Path("runtime_data/cloud"))
    parser.add_argument("--create-user", metavar="USERNAME")
    parser.add_argument("--secure-cookies", action="store_true", help="仅在 HTTPS 部署时启用")
    args = parser.parse_args()
    hub = Hub(args.data_dir, recover=not bool(args.create_user))
    if args.create_user:
        password = getpass.getpass("登录密码（至少 10 位）: ")
        if password != getpass.getpass("再次输入: "):
            parser.error("两次密码不一致")
        try:
            hub.add_user(args.create_user, password)
        except HubError as exc:
            parser.error(str(exc))
        print("账号已创建")
        return
    server = HubServer((args.host, args.port), hub, Path(__file__).parent / "web", args.secure_cookies)
    print(f"云端服务已启动，端口 {server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
