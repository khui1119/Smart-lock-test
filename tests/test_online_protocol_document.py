import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from automation import online_protocol_document as online

URL = "http://wiki.example.test:10086/doc/743/"
TEXT = """# 示例 MQTT 协议
## 查询配置
Topic: access_device/v1/cmd/{#uuid}
```json
{"cmd":"getConfig","uuid":"example","serialNo":"1"}
```
Topic: access_device/v1/cmd/reply
```json
{"cmd":"getConfig","uuid":"example","serialNo":"1","code":"000000"}
```
"""


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "javascript:alert(1)", "http://u:p@wiki/doc/1/",
    "http://wiki/doc/1/?token=secret", "http://wiki/login/", "http://wiki/doc/../1/",
    "http://wiki/doc/0/", "http://wiki:bad/doc/1/", "http://wiki\\evil/doc/1/",
    "http://wiki/doc/1/\n", None, {},
])
def test_reject_invalid_or_credential_bearing_urls(url):
    with pytest.raises(ValueError):
        online.document_url(url)


def test_capture_requires_same_document_and_preserves_source():
    result = online.validate_capture(URL, {"sourceReference": URL + "#section", "documentText": TEXT})
    assert result["extraction"]["sourceReference"] == URL
    assert result["extraction"]["documentPreview"] == TEXT
    assert result["extraction"]["fields"]["transport"] == "mqtt"
    for different in ["http://other.test/doc/743/", URL.replace("743", "744")]:
        with pytest.raises(ValueError, match="不是指定"):
            online.validate_capture(URL, {"sourceReference": different, "documentText": TEXT})


def test_linked_configuration_is_attached_without_replacing_protocol():
    config = '# MQTT配置\n| MQTT配置项 | 类型 | 默认值 | 说明 |\n| --- | --- | --- | --- |\n| base.volume | Int | 5 | 音量 |'
    payload = {'sourceReference': URL, 'documentText': TEXT, 'configurationDocuments': [
        {'sourceReference': URL.replace('743', '694'), 'documentText': config}]}
    result = online.validate_capture(URL, payload)['extraction']
    assert result['fields']['mqttDetails']['configurationFields'][0]['path'] == 'base.volume'
    assert result['documentPreview'] == TEXT
    payload['configurationDocuments'][0]['sourceReference'] = 'https://other.test/doc/694/'
    with pytest.raises(ValueError, match='同一知识库'):
        online.validate_capture(URL, payload)
    payload.pop('configurationDocuments')
    payload['configurationErrors'] = [URL.replace('743', '694')]
    with pytest.raises(ValueError, match='关联配置文档读取失败'):
        online.validate_capture(URL, payload)


@pytest.mark.parametrize("payload", [
    {"error": "未登录"}, {}, {"sourceReference": URL, "documentText": " "},
    {"sourceReference": URL, "documentText": "文" * 700000},
    {"sourceReference": URL, "documentText": "<h1>404</h1>"},
])
def test_empty_error_and_oversized_pages_never_become_drafts(payload):
    with pytest.raises(ValueError):
        online.validate_capture(URL, payload)


def test_session_result_is_consumed_once_and_cancel_terminates_only_its_process(monkeypatch):
    process = Mock()
    process.poll.return_value = None
    monkeypatch.setattr(online, "_SESSIONS", {
        "test": {"created": online.time.monotonic(), "process": process, "result": {"ok": True, "state": "complete"}}
    })
    assert online.online_api("poll", {"sessionId": "test"})["state"] == "complete"
    with pytest.raises(ValueError):
        online.online_api("poll", {"sessionId": "test"})
    online._SESSIONS["test"] = {"created": online.time.monotonic(), "process": process, "result": None}
    online.online_api("cancel", {"sessionId": "test"})
    process.terminate.assert_called_once()
    assert not online._SESSIONS


def test_collector_does_not_log_document_or_authentication(monkeypatch):
    payload = {"sourceReference": URL, "documentText": TEXT}
    process = Mock(returncode=0)
    process.communicate.return_value = ("ignored diagnostic\n" + online._PREFIX + json.dumps(payload), None)
    session = {"process": process, "url": URL, "result": None}
    online._collect(session)
    assert session["result"]["state"] == "complete"
    process.communicate.return_value = ("", None)
    session["result"] = None
    online._collect(session)
    assert session["result"]["state"] == "cancelled"


def test_native_browser_uses_private_session_and_no_python_api(monkeypatch, capsys):
    window = Mock()
    window.get_current_url.return_value = URL
    window.evaluate_js.return_value = {"sourceReference": URL, "documentText": TEXT}
    fake = SimpleNamespace(create_window=Mock(return_value=window), start=Mock())
    # Test our callbacks without opening a browser or connecting to the network.
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setitem(sys.modules, "webview.menu", SimpleNamespace(
        Menu=lambda title, items: items,
        MenuAction=lambda title, callback: (title, callback),
    ))
    online.run_document_window(URL)
    kwargs = fake.start.call_args.kwargs
    assert kwargs["private_mode"] is True
    assert "js_api" not in fake.create_window.call_args.kwargs
    menus = dict(kwargs["menu"][0])
    menus["登录知识库"]()
    window.load_url.assert_called_with("http://wiki.example.test:10086/login/")
    menus["回到目标文档"]()
    window.load_url.assert_called_with(URL)
    window.get_current_url.return_value = URL.replace("743", "744")
    menus["读取并导入此文档"]()
    window.evaluate_js.assert_not_called()
    window.get_current_url.return_value = URL
    menus["读取并导入此文档"]()
    window.destroy.assert_called_once()
    assert online._PREFIX in capsys.readouterr().out


def test_native_capture_collects_linked_document_before_finishing(monkeypatch, capsys, tmp_path):
    window = Mock()
    window.get_current_url.return_value = URL
    link = URL.replace('743', '694')
    def evaluate(script, callback=None):
        if callback:
            # Check the assembled executable script as well as callback wiring.
            import subprocess
            path = tmp_path / 'linked.js'
            path.write_text(script, encoding='utf-8')
            subprocess.run(['node', '--check', str(path)], check=True, capture_output=True)
            callback({'configurationDocuments': [{'sourceReference': link, 'documentText': 'MQTT配置'}], 'configurationErrors': []})
        else:
            return {'sourceReference': URL, 'documentText': TEXT, 'configurationLinks': [link]}
    window.evaluate_js.side_effect = evaluate
    fake = SimpleNamespace(create_window=Mock(return_value=window), start=Mock())
    monkeypatch.setitem(sys.modules, 'webview', fake)
    monkeypatch.setitem(sys.modules, 'webview.menu', SimpleNamespace(
        Menu=lambda title, items: items, MenuAction=lambda title, callback: (title, callback)))
    online.run_document_window(URL)
    dict(fake.start.call_args.kwargs['menu'][0])['读取并导入此文档']()
    window.destroy.assert_called_once()
    payload = json.loads(capsys.readouterr().out.split(online._PREFIX)[1])
    assert payload['configurationDocuments'][0]['sourceReference'] == link


@pytest.mark.parametrize("client,origin,host,content_type,allowed", [
    ("127.0.0.1", "http://127.0.0.1:8765", "127.0.0.1:8765", "application/json", True),
    ("127.0.0.1", "http://evil.test", "127.0.0.1:8765", "application/json", False),
    ("127.0.0.1", "http://evil.test", "evil.test", "application/json", False),
    ("192.168.1.20", "http://127.0.0.1:8765", "127.0.0.1:8765", "application/json", False),
    ("127.0.0.1", "", "127.0.0.1:8765", "application/json", False),
    ("127.0.0.1", "http://127.0.0.1:8765", "127.0.0.1:8765", "text/plain", False),
])
def test_native_window_requires_local_same_origin_json_request(monkeypatch, client, origin, host, content_type, allowed):
    from email.message import Message
    from mqtt_visual_runner import Handler
    headers = Message()
    headers["Origin"], headers["Host"], headers["Content-Type"] = origin, host, content_type
    api = Mock(return_value={"ok": True})
    monkeypatch.setattr(online, "online_api", api)
    handler = SimpleNamespace(headers=headers, client_address=(client, 1234),
                              path="/api/online-protocol/start", read_json=lambda: {"url": URL},
                              write_json=Mock())
    Handler.do_POST(handler)
    assert api.called is allowed
    if not allowed:
        assert handler.write_json.call_args.args[1] == 403
