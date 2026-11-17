"""Outbound-only Windows executor. Run one instance beside each user's devices."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from automation.cloud_protocol import MAX_BODY, REPORT_ROUTES, VERSION, allowed_request, collect_report_files, json_bytes


def request_json(url: str, body: dict | None = None, token: str = "", executor_token: str = "", timeout: float = 40) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if executor_token:
        headers["X-Smartlock-Executor"] = executor_token
    request = urllib.request.Request(url, json_bytes(body) if body is not None else None, headers)
    # Neither corporate proxies nor HTTP redirects may receive agent credentials/local API calls.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        data = response.read(MAX_BODY + 1)
        if len(data) > MAX_BODY:
            raise ValueError("响应超过大小限制")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("响应不是 JSON 对象")
        return response.status, result


def execute_job(job: dict, local_url: str, local_token: str, report_root: Path, profile_path: Path | None = None) -> dict:
    """One local dispatch only. Transport failure never replays a device operation."""
    if not isinstance(job.get("id"), str) or not re.fullmatch(r"[a-f0-9]{32}", job["id"]):
        raise ValueError("无效请求标识")
    if not allowed_request(job.get("method"), job.get("path")) or not isinstance(job.get("body"), dict):
        raise ValueError("不允许的执行请求")
    try:
        context = job.get("cloudContext")
        request_body = dict(job["body"])
        if context is not None:
            if profile_path is None or not isinstance(context, dict):
                raise ValueError("缺少云端型号缓存目录")
            from automation.device_profiles import DeviceProfileCatalog
            snapshot = DeviceProfileCatalog.from_document(context.get("profiles"), strict=True)
            # This is an execution cache, refreshed from the cloud snapshot, never uploaded as authority.
            with _PROFILE_CACHE_LOCK:
                snapshot.save(profile_path)
            if job.get("path") == "/api/ble/run" and isinstance(context.get("bleCases"), dict):
                request_body["_cloudCustomCaseCatalog"] = context["bleCases"]
                if isinstance(context.get("protocolCatalog"), dict):
                    request_body["_cloudProtocolCatalog"] = context["protocolCatalog"]
        status, body = request_json(local_url + job["path"], request_body if job["method"] == "POST" else None,
                                    executor_token=local_token, timeout=3600)
        files = []
        if job["path"] in REPORT_ROUTES and status < 400 and body.get("ok", True):
            body, files = collect_report_files(body, report_root, job["id"])
        return {"result": {"status": status, "body": body}, "files": files}
    except Exception:
        return {"result": {"status": 502, "body": {"ok": False, "error": "本地请求失败，结果未知；不会自动重发。报告如已生成仍保留在本机。"}}, "files": []}


def prepare_data(root: Path):
    source = Path(__file__).resolve().parent
    for relative in ("config/default.json", "profiles/device_profiles.json"):
        target = root / relative
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, target)


_PROFILE_CACHE_LOCK = threading.Lock()


def message_box(message: str, title: str = "DeviceTest 设备桥", error: bool = False) -> None:
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, title, 0x10 if error else 0x40)
    else:
        print(message, file=sys.stderr if error else sys.stdout)


def install_bridge() -> Path:
    """Install for the current Windows user and register the devicetest URI scheme."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise RuntimeError("设备桥安装仅支持打包后的 Windows EXE")
    import winreg
    install_dir = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "DeviceTest"
    target = install_dir / "DeviceTestBridge.exe"
    install_dir.mkdir(parents=True, exist_ok=True)
    source = Path(sys.executable).resolve()
    if source != target.resolve():
        shutil.copy2(source, target)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\devicetest") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:DeviceTest Protocol")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\devicetest\shell\open\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f'"{target}" "%1"')
    return target


def parse_connect_uri(uri: str) -> tuple[str, str]:
    parsed = urlsplit(uri)
    if parsed.scheme.lower() != "devicetest" or parsed.netloc.lower() != "connect" or parsed.path not in {"", "/"}:
        raise ValueError("无效的设备桥启动链接")
    values = parse_qs(parsed.query, strict_parsing=True)
    if set(values) != {"server", "code"} or len(values["server"]) != 1 or len(values["code"]) != 1:
        raise ValueError("设备桥启动链接缺少连接信息")
    cloud = values["server"][0].rstrip("/")
    code = values["code"][0].strip()
    endpoint = urlsplit(cloud)
    if endpoint.scheme not in {"http", "https"} or not endpoint.hostname or endpoint.path or endpoint.query or endpoint.fragment or endpoint.username or endpoint.password:
        raise ValueError("云端地址无效")
    if not re.fullmatch(r"[A-Fa-f0-9]{12}", code):
        raise ValueError("一次性授权已损坏，请返回网页重新连接")
    return cloud, code.upper()


def run_executor(cloud: str, token: str, data_dir: Path):
    os.environ["SMARTLOCK_AUTOMATION_DATA_DIR"] = str(data_dir.resolve())
    prepare_data(data_dir)
    # Import after choosing this executor's private data directory.
    import mqtt_visual_runner as runner
    local_token = secrets.token_urlsafe(32)
    local_server = runner.ServiceHttpServer(("127.0.0.1", 0), runner.Handler)
    local_server.executor_token = local_token
    threading.Thread(target=local_server.serve_forever, daemon=True).start()
    local_url = f"http://127.0.0.1:{local_server.server_port}"
    boot = secrets.token_hex(16)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)
    active: set[concurrent.futures.Future] = set()
    stop = threading.Event()

    def work(job):
        result = execute_job(job, local_url, local_token, runner.REPORT_ROOT, data_dir / "profiles" / "device_profiles.json")
        envelope = {"version": VERSION, "boot": boot, "id": job["id"], **result}
        # Retrying a result upload is safe; execute_job is deliberately outside this loop.
        for _ in range(12):
            if stop.is_set():
                return
            try:
                status, _ = request_json(cloud + "/bridge/result", envelope, token, timeout=120)
                if status < 500:
                    return
            except (OSError, ValueError):
                pass
            stop.wait(5)
        print("结果上传未完成；不会重发设备请求，生成的报告仍保留在本机。", flush=True)

    print("执行端已启动；请在网页确认电脑在线。关闭程序即停止接收云端任务。", flush=True)
    disconnected = False
    try:
        while not stop.is_set():
            active = {future for future in active if not future.done()}
            try:
                status, value = request_json(cloud + "/bridge/poll", {
                    "version": VERSION, "boot": boot, "capacity": 8 - len(active),
                }, token)
                if status in (401, 403, 409):
                    print("执行端认证或版本失效，请重新配对或更新程序。", flush=True)
                    break
                if status != 200:
                    raise ValueError("云端不可用")
                if disconnected:
                    print("云端连接已恢复；未重发任何设备请求。", flush=True)
                    disconnected = False
                if value.get("job"):
                    active.add(pool.submit(work, value["job"]))
            except (OSError, ValueError):
                if not disconnected:
                    print("云端暂时离线，正在重连。已领取的设备请求不会再次执行。", flush=True)
                    disconnected = True
                stop.wait(5)
    except KeyboardInterrupt:
        print("正在停止执行端。", flush=True)
    finally:
        stop.set()
        from automation.mqtt_bridge_transport import stop_bridge_transports
        stop_bridge_transports()
        runner.EMBEDDED_BROKER.stop()
        local_server.shutdown()
        local_server.server_close()
        pool.shutdown(wait=True, cancel_futures=True)
        stop_bridge_transports()


def main():
    parser = argparse.ArgumentParser(description="智能锁 Windows 本地执行端")
    parser.add_argument("uri", nargs="?", help=argparse.SUPPRESS)
    parser.add_argument("--cloud", help="云端地址，例如 http://服务器IP:8080")
    parser.add_argument("--pair", action="store_true", help="重新输入配对码")
    parser.add_argument("--name", default=socket.gethostname())
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).parent / "runtime_data" / "executor")
    args = parser.parse_args()
    if getattr(sys, "frozen", False) and not args.uri and not args.cloud:
        try:
            install_bridge()
            message_box("设备桥已安装。请返回网页，点击“连接本机设备”。")
        except Exception as exc:
            message_box(f"设备桥安装失败：{exc}", error=True)
        return
    uri_connection = parse_connect_uri(args.uri) if args.uri else None
    if uri_connection and getattr(sys, "frozen", False):
        install_bridge()
        args.data_dir = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "DeviceTest" / "runtime_data"
    args.data_dir = args.data_dir.resolve()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    # An OS lock is released automatically after a crash; two instances cannot share credentials/data.
    lock_file = (args.data_dir / "executor.lock").open("a+b")
    lock_file.seek(0)
    if os.name == "nt":
        import msvcrt
        if not (args.data_dir / "executor.lock").stat().st_size:
            lock_file.write(b"0")
            lock_file.flush()
        lock_file.seek(0)
        try:
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            parser.error("此目录的执行端已运行，请关闭旧进程")
    else:
        import fcntl
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            parser.error("此目录的执行端已运行")
    credentials = args.data_dir / "cloud-agent.json"
    saved = json.loads(credentials.read_text(encoding="utf-8")) if credentials.is_file() else {}
    cloud = (uri_connection[0] if uri_connection else args.cloud or saved.get("cloud") or input("云端地址: ").strip()).rstrip("/")
    parsed = urlsplit(cloud)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        parser.error("请输入 http(s)://服务器IP:端口，不含路径或账号")
    token = None if uri_connection else saved.get("token") if saved.get("cloud") == cloud and not args.pair else None
    if not token:
        if uri_connection:
            code = uri_connection[1]
        else:
            import getpass
            code = getpass.getpass("网页中的一次性配对码: ").strip()
        status, value = request_json(cloud + "/bridge/enroll", {"code": code, "name": args.name, "version": VERSION})
        if status != 200:
            parser.error(value.get("error", "配对失败"))
        token = value["token"]
        credentials.write_text(json.dumps({"cloud": cloud, "token": token}, indent=2), encoding="utf-8")
        credentials.chmod(0o600)
    try:
        identity = hashlib.sha256((cloud + token).encode()).hexdigest()[:24]
        run_executor(cloud, token, args.data_dir / "bindings" / identity)
    finally:
        lock_file.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if getattr(sys, "frozen", False):
            message_box(f"设备桥启动失败：{exc}", error=True)
        else:
            raise
