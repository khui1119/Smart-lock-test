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
        data = payload.get("data") or {}
        self.order.append(("event", payload.get("cmd"), data.get("type"), data.get("value"), data.get("result")))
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
    def __init__(
        self,
        order,
        client,
        *,
        emitted_password="123456",
        open_error=None,
        lock_error=None,
        omitted_reports=None,
        password_report_order=("access", "lock_open"),
    ):
        self.order = order
        self.client = client
        self.emitted_password = emitted_password
        self.open_error = open_error
        self.lock_error = lock_error
        self.omitted_reports = set(omitted_reports or [])
        self.password_report_order = tuple(password_report_order)
        self.key_sequences = []
        self.workflows = []
        self.stop_calls = 0

    def preflight(self, required_keys, workflow_names):
        self.order.append(("preflight", list(required_keys), list(workflow_names)))
        return {"motion": {"load_limit": 270}}

    def run_key_sequence(self, keys, cancel_event):
        if cancel_event.is_set():
            raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
        self.key_sequences.append(list(keys))
        self.order.append(("keys", list(keys)))
        if keys == ["锁定"] and self.lock_error:
            raise self.lock_error
        if "OK" in keys:
            for report_name in self.password_report_order:
                if report_name in self.omitted_reports:
                    continue
                if report_name == "access":
                    event = protocol.event_report(
                        "access",
                        "114C27",
                        {"type": 0, "code": self.emitted_password, "time": 1780000000, "result": 0},
                    )
                    self.client.emit(event.payload)
                elif report_name == "lock_open":
                    self.client.emit(protocol.event_report("alarm", "114C27", {"type": 1, "value": "1"}).payload)
        if keys == ["锁定"] and "lock_close" not in self.omitted_reports:
            self.client.emit(protocol.event_report("alarm", "114C27", {"type": 1, "value": "0"}).payload)
        return RobotActionResult("动态密码输入", 20, 11, {"message": "完成"})

    def run_saved_workflow(self, name, cancel_event):
        self.workflows.append(name)
        self.order.append(("workflow", name))
        if name == "开门轨迹" and self.open_error:
            raise self.open_error
        if name == "开门轨迹" and "door_open" not in self.omitted_reports:
            self.client.emit(protocol.event_report("alarm", "114C27", {"type": 0, "value": "1"}).payload)
        if name == "关门轨迹" and "door_close" not in self.omitted_reports:
            self.client.emit(protocol.event_report("alarm", "114C27", {"type": 0, "value": "0"}).payload)
        return RobotActionResult(name, 30, 22, {"message": "完成"})

    def stop_workflow(self):
        self.stop_calls += 1


def physical_request(**overrides):
    request = {
        "uuid": "114C27",
        "password": "123456",
        "eventTimeout": 1,
        "broker": {"host": "127.0.0.1", "port": 1883, "keepalive": 30},
        "robot": {"openWorkflow": "开门轨迹", "closeWorkflow": "关门轨迹"},
    }
    request.update(overrides)
    return request


def build_session(
    *,
    password="123456",
    emitted_password=None,
    open_error=None,
    lock_error=None,
    omitted_reports=None,
    password_report_order=("access", "lock_open"),
):
    order = []
    mqtt = FakeMqttClient(order)
    robot = FakeRobot(
        order,
        mqtt,
        emitted_password=emitted_password or password,
        open_error=open_error,
        lock_error=lock_error,
        omitted_reports=omitted_reports,
        password_report_order=password_report_order,
    )
    session = MqttPasswordDoorSession(
        physical_request(password=password),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        auto_start=False,
    )
    return session, mqtt, robot, order


def test_dynamic_password_waits_for_suback_and_locks_after_door_close():
    session, mqtt, robot, order = build_session()

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.key_sequences == [
        ["1", "2", "3", "4", "5", "6", "OK"],
        ["锁定"],
    ]
    assert order.index(("suback", protocol.EVENT_TOPIC)) < order.index(("keys", robot.key_sequences[0]))
    assert robot.workflows == ["开门轨迹", "关门轨迹"]
    preflight = next(item for item in order if item[0] == "preflight")
    assert "锁定" in preflight[1]
    assert order.index(("workflow", "关门轨迹")) < order.index(("keys", ["锁定"]))
    access_report = ("event", "access", 0, None, 0)
    lock_open_report = ("event", "alarm", 1, "1", None)
    door_open_report = ("event", "alarm", 0, "1", None)
    door_close_report = ("event", "alarm", 0, "0", None)
    lock_close_report = ("event", "alarm", 1, "0", None)
    assert order.index(("keys", robot.key_sequences[0])) < order.index(access_report)
    assert order.index(access_report) < order.index(lock_open_report)
    assert order.index(lock_open_report) < order.index(("workflow", "开门轨迹"))
    assert order.index(("workflow", "开门轨迹")) < order.index(door_open_report)
    assert order.index(door_open_report) < order.index(("workflow", "关门轨迹"))
    assert order.index(("workflow", "关门轨迹")) < order.index(door_close_report)
    assert order.index(door_close_report) < order.index(("keys", ["锁定"]))
    assert order.index(("keys", ["锁定"])) < order.index(lock_close_report)
    assert any(action["name"] == "关门后按锁定键" for action in status["actions"])
    assert [action["name"] for action in status["actions"] if action.get("topic")] == [
        "MQTT 密码通行上报",
        "MQTT 开锁上报",
        "MQTT 开门上报",
        "MQTT 关门上报",
        "MQTT 关锁上报",
    ]
    assert status["peakLoad"] == 22
    assert [published[0] for published in mqtt.published] == [protocol.event_reply_topic("114C27")] * 5
    assert [published[1]["cmd"] for published in mqtt.published] == ["access", "alarm", "alarm", "alarm", "alarm"]
    assert all(published[1]["code"] == "000000" for published in mqtt.published)
    assert all(published[2].waited for published in mqtt.published)
    assert mqtt.stopped is True


def test_second_password_covers_remaining_digits_and_locks():
    session, _mqtt, robot, _order = build_session(password="789000")

    session.run()

    assert session.status()["status"] == "passed"
    assert robot.key_sequences == [["7", "8", "9", "0", "0", "0", "OK"], ["锁定"]]


def test_password_access_and_lock_open_reports_can_arrive_in_either_order():
    session, _mqtt, _robot, _order = build_session(password_report_order=("lock_open", "access"))

    session.run()
    report_names = [action["name"] for action in session.status()["actions"] if action.get("topic")]

    assert session.status()["status"] == "passed"
    assert report_names[:2] == ["MQTT 开锁上报", "MQTT 密码通行上报"]


def test_alarm_state_matching_requires_same_uuid_type_and_value():
    session, _mqtt, _robot, _order = build_session()
    matching = {
        "topic": protocol.EVENT_TOPIC,
        "payload": protocol.event_report("alarm", "114C27", {"type": 1, "value": "0"}).payload,
    }
    wrong_uuid = {
        "topic": protocol.EVENT_TOPIC,
        "payload": protocol.event_report("alarm", "OTHER", {"type": 1, "value": "0"}).payload,
    }

    assert session._alarm_matches(matching, 1, "0")
    assert not session._alarm_matches(wrong_uuid, 1, "0")
    assert not session._alarm_matches(matching, 1, "1")


def test_wrong_password_access_event_does_not_pass():
    session, _mqtt, robot, _order = build_session(emitted_password="999999")
    session.event_timeout = 0.01

    session.run()
    status = session.status()

    assert status["status"] == "failed"
    assert status["errorCode"] == "ACCESS_REPORT_TIMEOUT"
    assert robot.workflows == []


@pytest.mark.parametrize(
    ("omitted_report", "error_code", "phase", "expected_workflows", "expected_key_sequences"),
    [
        ("lock_open", "LOCK_OPEN_REPORT_TIMEOUT", "password_reports", [], 1),
        ("door_open", "DOOR_OPEN_REPORT_TIMEOUT", "door_open_report", ["开门轨迹"], 1),
        ("door_close", "DOOR_CLOSE_REPORT_TIMEOUT", "door_close_report", ["开门轨迹", "关门轨迹"], 1),
        ("lock_close", "LOCK_CLOSE_REPORT_TIMEOUT", "door_lock_report", ["开门轨迹", "关门轨迹"], 2),
    ],
)
def test_missing_state_report_stops_physical_closure(
    omitted_report,
    error_code,
    phase,
    expected_workflows,
    expected_key_sequences,
):
    session, _mqtt, robot, _order = build_session(omitted_reports={omitted_report})
    session.event_timeout = 0.01

    session.run()
    status = session.status()

    assert status["status"] == "failed"
    assert status["errorCode"] == error_code
    assert status["phase"] == phase
    assert robot.workflows == expected_workflows
    assert len(robot.key_sequences) == expected_key_sequences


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


def test_lock_key_failure_is_classified_after_close():
    lock_error = PhysicalScenarioError("ROBOT_ACTION_FAILED", "锁定键没有按到", "按键 1/1")
    session, _mqtt, robot, _order = build_session(lock_error=lock_error)

    session.run()
    status = session.status()

    assert status["status"] == "failed"
    assert status["phase"] == "door_lock"
    assert status["errorCode"] == "LOCK_KEY_FAILED"
    assert robot.workflows == ["开门轨迹", "关门轨迹"]


def test_physical_password_must_have_exactly_six_digits():
    order = []
    mqtt = FakeMqttClient(order)
    robot = FakeRobot(order, mqtt)

    with pytest.raises(PhysicalScenarioError, match="必须是 6 位数字"):
        MqttPasswordDoorSession(
            physical_request(password="12345"),
            mqtt_factory=lambda: mqtt,
            robot=robot,
            auto_start=False,
        )


def test_cancelled_session_never_presses_a_key():
    session, _mqtt, robot, _order = build_session()
    session.cancel_event.set()

    session.run()

    assert session.status()["status"] == "cancelled"
    assert robot.key_sequences == []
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

    client.run_key_sequence(list("789000") + ["OK"], threading.Event())

    assert [body["key_name"] for _method, _path, body in requests] == ["7", "8", "9", "0", "0", "0", "OK"]
    assert all(path == "/api/workflows/test-step" for _method, path, _body in requests)


def test_robot_service_is_restricted_to_loopback():
    with pytest.raises(PhysicalScenarioError, match="本机 HTTP 地址"):
        RobotHttpClient({"baseUrl": "http://192.168.1.20:8877"})


def test_physical_case_is_dangerous_and_not_selected_by_default():
    case_id = "insertPermission.password.physical"
    listed = {item["id"]: item for item in list_cases()}

    assert COMMAND_PRESETS[case_id]["data"] == {"type": 0, "code": "123456", "repeat": 0}
    assert COMMAND_PRESETS[case_id]["physicalScenario"] == "mqttPasswordDoor"
    assert COMMAND_PRESETS[case_id]["physicalPasswords"] == ["123456", "789000"]
    assert set("".join(COMMAND_PRESETS[case_id]["physicalPasswords"])) == set("0123456789")
    assert case_id in DANGEROUS_PRESETS
    assert listed[case_id]["dangerous"] is True
    assert listed[case_id]["defaultSelected"] is False
    assert listed[case_id]["physicalScenario"] == "mqttPasswordDoor"
    assert listed[case_id]["physicalPasswords"] == ["123456", "789000"]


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
    assert 'result.physical = await runMqttPasswordDoorCoverage(request)' in app
    assert 'result.restorations.push(...await runMqttPhysicalCleanup(request))' in app
    assert 'runMqttPasswordDoorScenario(physicalRequest)' in app
    assert 'insertAndVerifyPhysicalPassword(request, password)' in app
    assert 'buildPhysicalMqttRequest(request, "delPermission", { type, code })' in app
    assert "physicalPasswordPreflightPlan(" in app
    assert 'request: buildPhysicalMqttRequest(request, "getPermission", plan.verification.query)' in app
    assert 'kind: "permissionNotContains"' in app
    assert 'await postJson("/api/physical/stop"' in app
