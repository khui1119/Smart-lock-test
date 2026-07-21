import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import mqtt_protocol as protocol
from automation.cases import COMMAND_PRESETS, DANGEROUS_PRESETS, list_cases
from automation.physical_runtime import (
    MqttPasswordDoorSession,
    PhysicalScenarioError,
    RobotActionResult,
    RobotHttpClient,
)


ROOT = Path(__file__).resolve().parents[1]


class PublishInfo:
    def __init__(self):
        self.waited = False

    def wait_for_publish(self, timeout=None):
        self.waited = True


class FakeMqttClient:
    def __init__(self, order):
        self.order = order
        self.on_connect = None
        self.on_subscribe = None
        self.on_message = None
        self.published = []
        self.connected = None
        self.stopped = False

    def username_pw_set(self, username, password):
        self.credentials = (username, password)

    def connect(self, host, port, keepalive=30):
        self.connected = (host, port, keepalive)

    def loop_start(self):
        self.on_connect(self, None, None, 0)

    def subscribe(self, topic, qos=0):
        self.order.append(("subscribe", topic))
        self.on_subscribe(self, None, 1, [], None)
        self.order.append(("suback", topic))
        return 0, 1

    def emit(self, payload):
        message = SimpleNamespace(
            topic=protocol.EVENT_TOPIC,
            payload=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )
        self.on_message(self, None, message)

    def publish(self, topic, payload, qos=0):
        info = PublishInfo()
        self.published.append((topic, json.loads(payload), info))
        return info

    def loop_stop(self):
        self.stopped = True

    def disconnect(self):
        return None


class FakeRobot:
    def __init__(self, order, client, *, emitted_password="111444", open_error=None):
        self.order = order
        self.client = client
        self.emitted_password = emitted_password
        self.open_error = open_error
        self.keys = []
        self.workflows = []
        self.stop_calls = 0

    def preflight(self, required_keys, workflow_names):
        self.order.append(("preflight", list(required_keys), list(workflow_names)))
        return {"motion": {"load_limit": 270}}

    def run_key_sequence(self, keys, cancel_event):
        if cancel_event.is_set():
            raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
        self.keys = list(keys)
        self.order.append(("keys", list(keys)))
        event = protocol.event_report(
            "access",
            "114C27",
            {"type": 0, "code": self.emitted_password, "time": 1780000000, "result": 0},
        )
        self.client.emit(event.payload)
        return RobotActionResult("动态密码输入", 20, 11, {"message": "完成"})

    def run_saved_workflow(self, name, cancel_event):
        self.workflows.append(name)
        self.order.append(("workflow", name))
        if name == "开门轨迹" and self.open_error:
            raise self.open_error
        return RobotActionResult(name, 30, 22, {"message": "完成"})

    def stop_workflow(self):
        self.stop_calls += 1


def physical_request(**overrides):
    request = {
        "uuid": "114C27",
        "password": "111444",
        "eventTimeout": 1,
        "broker": {"host": "127.0.0.1", "port": 1883, "keepalive": 30},
        "robot": {"openWorkflow": "开门轨迹", "closeWorkflow": "关门轨迹"},
    }
    request.update(overrides)
    return request


def build_session(*, emitted_password="111444", open_error=None):
    order = []
    mqtt = FakeMqttClient(order)
    robot = FakeRobot(order, mqtt, emitted_password=emitted_password, open_error=open_error)
    session = MqttPasswordDoorSession(
        physical_request(),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        auto_start=False,
    )
    return session, mqtt, robot, order


def test_dynamic_password_waits_for_suback_and_completes_physical_closure():
    session, mqtt, robot, order = build_session()

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.keys == ["1", "1", "1", "4", "4", "4", "OK"]
    assert order.index(("suback", protocol.EVENT_TOPIC)) < order.index(("keys", robot.keys))
    assert robot.workflows == ["开门轨迹", "关门轨迹"]
    assert status["peakLoad"] == 22
    assert mqtt.published[0][0] == protocol.event_reply_topic("114C27")
    assert mqtt.published[0][1]["cmd"] == "access"
    assert mqtt.published[0][1]["code"] == "000000"
    assert mqtt.published[0][2].waited is True
    assert mqtt.stopped is True


def test_wrong_password_access_event_does_not_pass():
    session, _mqtt, robot, _order = build_session(emitted_password="999999")
    session.event_timeout = 0.01

    session.run()
    status = session.status()

    assert status["status"] == "failed"
    assert status["errorCode"] == "ACCESS_REPORT_TIMEOUT"
    assert robot.workflows == []


def test_open_door_load_failure_is_classified_after_password_success():
    load_error = PhysicalScenarioError(
        "ROBOT_LOAD_EXCEEDED",
        "连续 3 次负载超限，峰值 310，阈值 270",
        "开门轨迹",
        peak_load=310,
    )
    session, _mqtt, robot, _order = build_session(open_error=load_error)

    session.run()
    status = session.status()

    assert status["status"] == "failed"
    assert status["phase"] == "door_open"
    assert status["errorCode"] == "DOOR_OPEN_LOAD_EXCEEDED"
    assert status["peakLoad"] == 310
    assert "密码通行成功" in status["message"]
    assert robot.workflows == ["开门轨迹"]


def test_cancelled_session_never_presses_a_key():
    session, _mqtt, robot, _order = build_session()
    session.cancel_event.set()

    session.run()

    assert session.status()["status"] == "cancelled"
    assert robot.keys == []
    assert robot.workflows == []


def test_robot_http_client_generates_one_step_per_runtime_key(monkeypatch):
    client = RobotHttpClient({"baseUrl": "http://127.0.0.1:8877"})
    requests = []

    monkeypatch.setattr(client, "_request", lambda method, path, body=None: requests.append((method, path, body)) or {})
    monkeypatch.setattr(
        client,
        "_wait_workflow",
        lambda name, timeout, cancel_event: RobotActionResult(name, 1, 0, {}),
    )

    client.run_key_sequence(list("111444") + ["OK"], threading.Event())

    assert [body["key_name"] for _method, _path, body in requests] == ["1", "1", "1", "4", "4", "4", "OK"]
    assert all(path == "/api/workflows/test-step" for _method, path, _body in requests)


def test_robot_service_is_restricted_to_loopback():
    with pytest.raises(PhysicalScenarioError, match="本机 HTTP 地址"):
        RobotHttpClient({"baseUrl": "http://192.168.1.20:8877"})


def test_physical_case_is_dangerous_and_not_selected_by_default():
    case_id = "insertPermission.password.physical"
    listed = {item["id"]: item for item in list_cases()}

    assert COMMAND_PRESETS[case_id]["data"] == {"type": 0, "code": "111444", "repeat": 0}
    assert COMMAND_PRESETS[case_id]["physicalScenario"] == "mqttPasswordDoor"
    assert case_id in DANGEROUS_PRESETS
    assert listed[case_id]["dangerous"] is True
    assert listed[case_id]["defaultSelected"] is False
    assert listed[case_id]["physicalScenario"] == "mqttPasswordDoor"


def test_physical_runtime_stays_out_of_http_entrypoint():
    runner = (ROOT / "mqtt_visual_runner.py").read_text(encoding="utf-8")

    assert "from automation.physical_runtime import" in runner
    assert "class RobotHttpClient" not in runner
    assert "class MqttPasswordDoorSession" not in runner
    assert "/api/physical/mqtt/password-door/start" in runner


def test_frontend_orchestrates_physical_stage_and_password_cleanup():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    for field_id in {
        "robotBaseUrl",
        "robotOpenWorkflow",
        "robotCloseWorkflow",
        "robotEventTimeout",
        "robotStepTimeout",
        "robotWorkflowTimeout",
    }:
        assert f'id="{field_id}"' in index
    assert 'result.physical = await runMqttPasswordDoorScenario(request)' in app
    assert 'result.restorations.push(await runMqttPhysicalCleanup(request))' in app
    assert 'buildAdHocRequest("delPermission", { type, code })' in app
    assert 'kind: "permissionNotContains"' in app
    assert 'await postJson("/api/physical/stop"' in app
