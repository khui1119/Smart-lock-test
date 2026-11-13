"""Local, user-controlled MrDoc browser import. Authentication stays in WebView."""
from __future__ import annotations

import atexit
import json
import secrets
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit, urlunsplit

from automation.runtime_paths import is_frozen, read_resource_bytes, resource_path

_LOCK = threading.RLock()
_SESSIONS: dict[str, dict] = {}
_TTL = 15 * 60
_PREFIX = "SMARTLOCK_DOCUMENT:"


def document_url(value: str) -> str:
    import re
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 33 for c in value) or "\\" in value:
        raise ValueError("请输入有效的 MrDoc 文档链接")
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or not re.fullmatch(r"/doc/[1-9]\d*/?", parsed.path)):
        raise ValueError("请输入 http(s)://知识库地址/doc/文档编号/，不要包含账号、密码或查询参数")
    _ = parsed.port  # Reject malformed ports before opening a browser.
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/") + "/", "", ""))


def validate_capture(target: str, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("文档读取失败，请重新打开")
    if payload.get("error"):
        raise ValueError(str(payload["error"])[:200])
    if document_url(payload.get("sourceReference")) != target:
        raise ValueError("当前页面不是指定文档，请回到目标文档后重新读取")
    content = payload.get("documentText")
    if not isinstance(content, str) or not content.strip() or len(content.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("协议正文为空或超过 2 MiB")
    from automation.protocol_document_import import extract_protocol_document
    extracted = extract_protocol_document(target, content)
    from automation.protocol_config_inventory import attach_configuration_fields, configuration_fields
    documents = []
    linked_documents = payload.get('configurationDocuments', [])
    if not isinstance(linked_documents, list) or len(linked_documents) > 8:
        raise ValueError('关联配置文档最多支持8份')
    for linked in linked_documents:
        reference = document_url(linked.get('sourceReference'))
        if urlsplit(reference).netloc != urlsplit(target).netloc or urlsplit(reference).scheme != urlsplit(target).scheme:
            raise ValueError('关联配置文档必须来自同一知识库')
        body = linked.get('documentText', '')
        if not isinstance(body, str) or len(body.encode('utf-8')) > 2 * 1024 * 1024:
            raise ValueError('关联配置文档超过大小限制')
        if not configuration_fields(reference, body):
            raise ValueError('关联文档未识别到配置字段表：' + reference)
        documents.append((reference, body))
    if sum(len(body.encode('utf-8')) for _, body in documents) + len(content.encode('utf-8')) > 2 * 1024 * 1024:
        raise ValueError('协议和关联配置正文合计超过2 MiB')
    attach_configuration_fields(extracted, [(target, content), *documents])
    if payload.get('configurationErrors'):
        raise ValueError('关联配置文档读取失败，请确认有访问权限：' + '、'.join(payload['configurationErrors'])[:150])
    extracted["documentPreview"] = content
    return {"ok": True, "state": "complete", "extraction": extracted}


def _dispose(session: dict) -> None:
    process = session["process"]
    if process.poll() is None:
        process.terminate()
    session["result"] = {"ok": True, "state": "cancelled"}


def _collect(session: dict) -> None:
    try:
        output, _ = session["process"].communicate(timeout=_TTL)
        lines = [line[len(_PREFIX):] for line in output.splitlines() if line.startswith(_PREFIX)]
        if lines:
            result = validate_capture(session["url"], json.loads(lines[-1]))
        elif session["process"].returncode:
            result = {"ok": False, "error": "文档窗口启动失败，请检查 pywebview 和 Microsoft Edge WebView2 运行环境。"}
        else:
            result = {"ok": True, "state": "cancelled"}
    except subprocess.TimeoutExpired:
        session["process"].kill()
        session["process"].communicate()
        result = {"ok": False, "error": "登录或读取超过 15 分钟，请重新打开文档。"}
    except ValueError as exc:
        result = {"ok": False, "error": str(exc)[:200]}
    except Exception:
        result = {"ok": False, "error": "无法提取该文档，请确认已登录、页面正确且正文包含 MQTT 协议。"}
    with _LOCK:
        if session.get("result") is None:
            session["result"] = result


def online_api(action: str, body: dict) -> dict:
    with _LOCK:
        for key, session in list(_SESSIONS.items()):
            if time.monotonic() - session["created"] > _TTL:
                _dispose(session)
                del _SESSIONS[key]
        if action == "start":
            target = document_url(body.get("url"))
            if _SESSIONS:
                raise ValueError("已有文档读取窗口，请先完成或取消上一次导入。")
            command = [sys.executable]
            if not is_frozen():
                command.append(str(resource_path("mqtt_visual_runner.py")))
            command.extend(["--online-document-window", target])
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            token = secrets.token_urlsafe(32)
            session = {"process": process, "url": target, "created": time.monotonic(), "result": None}
            _SESSIONS[token] = session
            threading.Thread(target=_collect, args=(session,), daemon=True).start()
            return {"ok": True, "sessionId": token, "state": "pending"}
        token = body.get("sessionId")
        if not isinstance(token, str) or token not in _SESSIONS:
            raise ValueError("文档读取已结束或过期，请重新打开。")
        session = _SESSIONS[token]
        if action == "cancel":
            _dispose(session)
            del _SESSIONS[token]
            return {"ok": True, "state": "cancelled"}
        if action == "poll":
            result = session["result"]
            if result is not None:
                del _SESSIONS[token]
                return result
            return {"ok": True, "state": "pending"}
        raise ValueError("未知文档读取操作")


@atexit.register
def close_document_windows() -> None:
    with _LOCK:
        for session in _SESSIONS.values():
            _dispose(session)
        _SESSIONS.clear()


def run_document_window(target: str) -> None:
    """Separate process keeps WebView on its main thread, including packaged EXEs."""
    import webview
    from webview.menu import Menu, MenuAction
    if sys.stdout is None:
        # PyInstaller --noconsole keeps the inherited Windows pipe but omits sys.stdout.
        import ctypes
        import msvcrt
        import os
        get_handle = ctypes.windll.kernel32.GetStdHandle
        get_handle.restype = ctypes.c_void_p
        descriptor = msvcrt.open_osfhandle(get_handle(-11), os.O_WRONLY)
        sys.stdout = os.fdopen(descriptor, "w", encoding="utf-8")
    target = document_url(target)
    origin = urlunsplit((*urlsplit(target)[:2], "", "", ""))
    script = read_resource_bytes("web", "mrdoc-extract.js").decode("utf-8")
    window = webview.create_window("协议文档：登录后从“文档导入”菜单读取", target, width=1100, height=800)

    def deliver(payload):
        sys.stdout.write(_PREFIX + json.dumps(payload, ensure_ascii=True) + "\n")
        sys.stdout.flush()
        window.destroy()

    def capture() -> None:
        current = window.get_current_url()
        try:
            if document_url(current) != target:
                raise ValueError("请先点击“回到目标文档”，再读取正文")
            payload = window.evaluate_js(script)
            if not isinstance(payload, dict) or payload.get("error"):
                raise ValueError(payload.get("error") if isinstance(payload, dict) else "正文读取失败")
            if payload.get('configurationLinks'):
                def receive(value):
                    if not isinstance(value, dict) or 'configurationDocuments' not in value:
                        window.set_title('关联配置文档读取失败，请重试')
                        return
                    payload.update(value)
                    deliver(payload)
                # Fetch only explicit same-origin configuration links. No cookie export or server-side fetch.
                linked_script = """(async () => {
                    const result = {configurationDocuments: [], configurationErrors: []};
                    for (const url of LINKS) {
                        try {
                            const u = new URL(url);
                            if (u.origin !== window.location.origin) throw new Error('origin');
                            const response = await fetch(url, {credentials:'same-origin', redirect:'error', signal:AbortSignal.timeout(10000)});
                            if (!response.ok) throw new Error('http');
                            const html = await response.text();
                            if (html.length > 2 * 1024 * 1024) throw new Error('size');
                            const document = new DOMParser().parseFromString(html, 'text/html');
                            const location = {href:url, origin:u.origin};
                            const value = EXTRACT;
                            if (value.error) throw new Error('body');
                            result.configurationDocuments.push(value);
                        } catch (_) { result.configurationErrors.push(url); }
                    }
                    return result;
                })()""".replace('LINKS', json.dumps(payload['configurationLinks'])).replace('EXTRACT', script)
                window.evaluate_js(linked_script, callback=receive)
                return
        except Exception as exc:
            window.set_title(str(exc)[:160])
            return
        deliver(payload)

    menu = [Menu("文档导入", [
        MenuAction("登录知识库", lambda: window.load_url(origin + "/login/")),
        MenuAction("回到目标文档", lambda: window.load_url(target)),
        MenuAction("读取并导入此文档", capture),
        MenuAction("取消", window.destroy),
    ])]
    webview.start(gui="edgechromium", private_mode=True, debug=False, menu=menu)
