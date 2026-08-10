import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import ble_protocol
import mqtt_protocol as protocol
from automation.cases import (
    COMMAND_PRESETS,
    DANGEROUS_PRESETS,
    MQTT_FULL_FLOW_REPLACEMENTS,
    MQTT_SUITE_FULL,
    MQTT_SUITE_PROTOCOL,
    list_cases,
)
from automation.physical_runtime import (
    MqttPasswordDoorSession,
    PhysicalScenarioError,
    RobotActionResult,
    RobotHttpClient,
    SharedPhysicalMqttHub,
    validate_auto_lock_timing,
    validate_open_timeout_timing,
)


ROOT = Path(__file__).resolve().parents[1]


class PublishInfo:
    def __init__(self):
        self.waited = False

    def wait_for_publish(self, timeout=None):
        self.waited = True


class FakeMqttClient:
    def __init__(self, order, *, auto_control=False, auto_config=False, omitted_reports=None):
        self.order = order
        self.auto_control = auto_control
        self.auto_config = auto_config
        self.omitted_reports = set(omitted_reports or [])
        self.on_connect = None
        self.on_subscribe = None
        self.on_message = None
        self.published = []
        self.connected = None
        self.stopped = False
        self.loop_start_count = 0

    def username_pw_set(self, username, password):
        self.credentials = (username, password)

    def connect(self, host, port, keepalive=30):
        self.connected = (host, port, keepalive)

    def loop_start(self):
        self.loop_start_count += 1
        self.on_connect(self, None, None, 0)

    def subscribe(self, topic, qos=0):
        self.order.append(("subscribe", topic))
        self.on_subscribe(self, None, 1, [], None)
        self.order.append(("suback", topic))
        return 0, 1

    def emit(self, payload, topic=protocol.EVENT_TOPIC):
        data = payload.get("data") or {}
        self.order.append(("event", payload.get("cmd"), data.get("type"), data.get("value"), data.get("result")))
        message = SimpleNamespace(
            topic=topic,
            payload=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )
        self.on_message(self, None, message)

    def publish(self, topic, payload, qos=0):
        info = PublishInfo()
        parsed = json.loads(payload)
        self.published.append((topic, parsed, info))
        if self.auto_control and topic == protocol.command_topic("114C27") and parsed.get("cmd") == "control":
            command = parsed.get("data", {}).get("command")
            reply_name = "remote_open_reply" if command == 1 else "remote_close_reply"
            alarm_name = "lock_open" if command == 1 else "lock_close"
            if alarm_name not in self.omitted_reports:
                value = "1" if command == 1 else "0"
                self.emit(protocol.event_report("alarm", "114C27", {"type": 1, "value": value}).payload)
            if reply_name not in self.omitted_reports:
                self.emit(
                    protocol.cmd_reply("control", "114C27", parsed["serialNo"][:10]).payload,
                    protocol.CMD_REPLY_TOPIC,
                )
        if self.auto_config and topic == protocol.command_topic("114C27"):
            command = parsed.get("cmd")
            if command == "setConfig":
                self.emit(
                    protocol.cmd_reply(command, "114C27", parsed["serialNo"]).payload,
                    protocol.CMD_REPLY_TOPIC,
                )
            elif command == "getConfig":
                self.emit(
                    protocol.cmd_reply(
                        command,
                        "114C27",
                        parsed["serialNo"],
                        data={"doorInfo": {"unlock": 1}},
                    ).payload,
                    protocol.CMD_REPLY_TOPIC,
                )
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
        failed_access_result=1,
        automatic_lock_report=False,
        one_key_digit="",
    ):
        self.order = order
        self.client = client
        self.emitted_password = emitted_password
        self.open_error = open_error
        self.lock_error = lock_error
        self.omitted_reports = set(omitted_reports or [])
        self.password_report_order = tuple(password_report_order)
        self.failed_access_result = failed_access_result
        self.automatic_lock_report = automatic_lock_report
        self.one_key_digit = str(one_key_digit)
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
        if keys == [self.one_key_digit] and self.one_key_digit and "lock_open" not in self.omitted_reports:
            self.client.emit(protocol.event_report("alarm", "114C27", {"type": 1, "value": "1"}).payload)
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
                elif report_name == "access_failed":
                    event = protocol.event_report(
                        "access",
                        "114C27",
                        {
                            "type": 0,
                            "code": self.emitted_password,
                            "time": 1780000000,
                            "result": self.failed_access_result,
                        },
                    )
                    self.client.emit(event.payload)
                elif report_name == "lock_open":
                    self.client.emit(protocol.event_report("alarm", "114C27", {"type": 1, "value": "1"}).payload)
                elif report_name == "open_timeout":
                    self.client.emit(protocol.event_report("alarm", "114C27", {"type": 3}).payload)
                elif report_name == "door_open_early":
                    self.client.emit(protocol.event_report("alarm", "114C27", {"type": 0, "value": "1"}).payload)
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
        if name == "关门轨迹" and self.automatic_lock_report and "automatic_lock" not in self.omitted_reports:
            self.client.emit(protocol.event_report("alarm", "114C27", {"type": 1, "value": "0"}).payload)
        return RobotActionResult(name, 30, 22, {"message": "完成"})

    def stop_workflow(self):
        self.stop_calls += 1


class FakeBleSession:
    def __init__(self, order, *, one_key_status="0x00", one_key_reply=True):
        self.order = order
        self.one_key_status = one_key_status
        self.one_key_reply = one_key_reply
        self.lock_queries = 0
        self.stopped = False
        self.event_messages = []

    def status(self):
        return {
            "connected": True,
            "authenticated": True,
            "address": "D8:5F:77:EA:8B:D8",
            "heartbeatIntervalSeconds": 15,
        }

    def ensure_healthy(self):
        self.order.append(("ble_healthy",))

    def emit(self, payload):
        command = payload.get("cmd")
        data = payload.get("data") or {}
        self.order.append(
            ("event", command, data.get("type"), data.get("value"), data.get("result"))
        )
        if command == "alarm":
            alarm_type = int(data.get("type"))
            if alarm_type == 1:
                tag = "0x05"
                value = f"{int(data.get('value', 0)):02X}"
            elif alarm_type == 0:
                tag = "0x03"
                value = f"{int(data.get('value', 0)):02X}"
            else:
                tag = "0x03"
                value = "02"
            ble_payload = {
                "command": "0x70",
                "status": "0x00",
                "tlv": [{"tag": tag, "length": 1, "valueHex": value, "valueText": ""}],
                "businessLines": [],
                "outerRawHex": "",
            }
        else:
            code = str(data.get("code") or "").encode()
            name = b"test"
            record = (
                bytes([int(data.get("type", 0)), len(code)])
                + code
                + bytes([len(name)])
                + name
                + b"\x00\x00\x00\x00\x00"
                + bytes([int(data.get("result", 0))])
            )
            ble_payload = {
                "command": "0x16",
                "status": "0x00",
                "dataHex": record.hex().upper(),
                "tlv": [],
                "businessLines": [],
                "outerRawHex": "",
            }
        self.event_messages.append(
            {"topic": "BLE Notify", "payload": ble_payload, "receivedAt": time.time()}
        )

    def poll_events(self):
        events = list(self.event_messages)
        self.event_messages.clear()
        return events

    def clear_events(self):
        self.event_messages.clear()

    def write_and_wait(self, frame, timeout):
        self.order.append(("ble_write", frame.command, frame.data.hex().upper()))
        payload = {
            "command": f"0x{frame.command:02X}",
            "status": "0x00",
            "tlv": [],
            "rawHex": "",
            "outerRawHex": "",
        }
        if frame.command == 0x06:
            if not self.one_key_reply:
                received = []
            else:
                payload["status"] = self.one_key_status
                received = [{"topic": "BLE Notify", "payload": payload}]
        else:
            self.lock_queries += 1
            value = "01" if self.lock_queries == 1 else "00"
            payload["tlv"] = [{"tag": "0x06", "length": 1, "valueHex": value, "valueText": ""}]
            received = [{"topic": "BLE Notify", "payload": payload}]
        self.order.append(("ble_reply", frame.command, payload["status"], len(received)))
        return {
            "elapsedMs": 10,
            "published": {"topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame)},
            "replyTopic": "BLE Notify",
            "received": received,
        }

    def stop(self):
        self.stopped = True
        self.order.append(("ble_stop",))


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
    scenario="mqttPasswordDoor",
    auto_control=False,
    silence_policy="success",
    rejection_reason="",
    failed_access_result=1,
    auto_lock_enabled=0,
    automatic_lock_report=False,
):
    order = []
    mqtt = FakeMqttClient(order, auto_control=auto_control, omitted_reports=omitted_reports)
    robot = FakeRobot(
        order,
        mqtt,
        emitted_password=emitted_password or password,
        open_error=open_error,
        lock_error=lock_error,
        omitted_reports=omitted_reports,
        password_report_order=password_report_order,
        failed_access_result=failed_access_result,
        automatic_lock_report=automatic_lock_report,
    )
    session = MqttPasswordDoorSession(
        physical_request(
            password=password,
            scenario=scenario,
            silencePolicy=silence_policy,
            silenceTimeout=1,
            rejectionReason=rejection_reason,
            autoLockEnabled=auto_lock_enabled,
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        auto_start=False,
    )
    return session, mqtt, robot, order


def test_shared_mqtt_hub_keeps_one_subscription_across_physical_cases():
    order = []
    mqtt = FakeMqttClient(order)
    hub = SharedPhysicalMqttHub(
        {"host": "127.0.0.1", "port": 1883, "keepalive": 30},
        mqtt_factory=lambda: mqtt,
    )

    first_robot = FakeRobot(order, mqtt)
    first = MqttPasswordDoorSession(
        physical_request(),
        mqtt_hub=hub,
        robot=first_robot,
        auto_start=False,
    )
    first.run()

    second_robot = FakeRobot(order, mqtt, emitted_password="789000")
    second = MqttPasswordDoorSession(
        physical_request(password="789000"),
        mqtt_hub=hub,
        robot=second_robot,
        auto_start=False,
    )
    second.run()

    assert first.status()["status"] == "passed"
    assert second.status()["status"] == "passed"
    assert mqtt.loop_start_count == 1
    assert mqtt.stopped is False
    assert [item[1] for item in order if item[0] == "subscribe"] == [
        protocol.EVENT_TOPIC,
        protocol.CMD_REPLY_TOPIC,
    ]
    assert any(event["type"] == "shared_mqtt_listener" for event in first.status()["events"])
    assert any(event["type"] == "shared_mqtt_listener" for event in second.status()["events"])

    hub.close()
    assert mqtt.stopped is True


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


def test_ble_one_key_unlock_waits_for_ble_success_before_digit_and_completes_physical_cycle():
    order = []
    mqtt = FakeMqttClient(order, auto_config=True)
    fake_ble = FakeBleSession(order)
    robot = FakeRobot(order, fake_ble, one_key_digit="7")
    session = MqttPasswordDoorSession(
        physical_request(
            scenario="mqttBleOneKeyUnlock",
            password="",
            physicalDigit="7",
            ble={"scanSn": "114C27", "authKey": "01234567890123456789012345678901", "timeout": 1},
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        ble_factory=lambda _config: order.append(("ble_connect",)) or fake_ble,
        auto_start=False,
    )

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.key_sequences == [["7"], ["锁定"]]
    assert robot.workflows == ["开门轨迹", "关门轨迹"]
    assert fake_ble.stopped is True
    assert [item[1] for item in order if item[0] == "subscribe"] == []
    one_key_write = next(index for index, item in enumerate(order) if item[:2] == ("ble_write", 0x06))
    one_key_reply = next(index for index, item in enumerate(order) if item[:2] == ("ble_reply", 0x06))
    digit_press = order.index(("keys", ["7"]))
    unlock_report = order.index(("event", "alarm", 1, "1", None))
    assert one_key_write < one_key_reply < digit_press < unlock_report
    assert [item[1] for item in order if item[0] == "ble_write"] == [0x06, 0x01, 0x01]
    assert any(action.get("kind") == "bleConnection" for action in status["actions"])
    assert sum(action.get("kind") == "ble" for action in status["actions"]) == 3
    assert status["events"][-1] == {"type": "ble_session", "status": "disconnected"}


def test_ble_password_physical_cycle_uses_only_ble_notify_events():
    order = []
    mqtt = FakeMqttClient(order)
    fake_ble = FakeBleSession(order)
    robot = FakeRobot(order, fake_ble)
    session = MqttPasswordDoorSession(
        physical_request(
            scenario="mqttPasswordDoor",
            eventTransport="ble",
            ble={"sessionId": "shared", "timeout": 1},
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        ble_factory=lambda _config: fake_ble,
        auto_start=False,
    )

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert not [item for item in order if item[0] == "subscribe"]
    assert not mqtt.published
    assert [action["name"] for action in status["actions"] if action.get("kind") == "bleEvent"] == [
        "BLE Notify 密码通行上报",
        "BLE Notify 开锁上报",
        "BLE Notify 开门上报",
        "BLE Notify 关门上报",
        "BLE Notify 关锁上报",
    ]


def test_ble_physical_failure_recovery_confirms_close_and_lock_via_ble_notify():
    order = []
    mqtt = FakeMqttClient(order)
    fake_ble = FakeBleSession(order)
    robot = FakeRobot(
        order,
        fake_ble,
        open_error=PhysicalScenarioError(
            "ROBOT_LOAD_EXCEEDED",
            "负载超限",
            "door_open",
            peak_load=300,
        ),
    )
    session = MqttPasswordDoorSession(
        physical_request(
            scenario="mqttPasswordDoor",
            eventTransport="ble",
            ble={"sessionId": "shared", "timeout": 1},
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        ble_factory=lambda _config: fake_ble,
        auto_start=False,
    )

    session.run()
    status = session.status()

    assert status["status"] == "failed"
    assert status["safetyRecovery"]["status"] == "passed"
    recovery_names = [action["name"] for action in status["safetyRecovery"]["actions"]]
    assert "失败恢复：BLE Notify 关门上报" in recovery_names
    assert "失败恢复：BLE Notify 关锁上报" in recovery_names
    assert not mqtt.published


def test_ble_one_key_unlock_reuses_batch_session_without_disconnecting_after_case():
    order = []
    mqtt = FakeMqttClient(order, auto_config=True)
    fake_ble = FakeBleSession(order)
    robot = FakeRobot(order, fake_ble, one_key_digit="8")
    session = MqttPasswordDoorSession(
        physical_request(
            scenario="mqttBleOneKeyUnlock",
            password="",
            physicalDigit="8",
            ble={
                "sessionId": "batch-ble-session",
                "scanSn": "114C27",
                "authKey": "01234567890123456789012345678901",
                "timeout": 1,
            },
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        ble_factory=lambda _config: fake_ble,
        auto_start=False,
    )

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert fake_ble.stopped is False
    assert any(action.get("name") == "复用批次 BLE 连接" for action in status["actions"])
    assert status["events"][-1] == {"type": "ble_session", "status": "retained_for_batch"}


def test_ble_one_key_unlock_accepts_auto_lock_after_close_without_pressing_lock_key(monkeypatch):
    monkeypatch.setattr("automation.physical_runtime.PHYSICAL_CYCLE_SETTLE_SECONDS", 0.01)
    order = []
    mqtt = FakeMqttClient(order, auto_config=True)
    fake_ble = FakeBleSession(order)
    robot = FakeRobot(order, fake_ble, one_key_digit="4", automatic_lock_report=True)
    session = MqttPasswordDoorSession(
        physical_request(
            scenario="mqttBleOneKeyUnlock",
            password="",
            physicalDigit="4",
            ble={"sessionId": "shared", "timeout": 1},
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        ble_factory=lambda _config: fake_ble,
        auto_start=False,
    )

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.key_sequences == [["4"]]
    assert any(action.get("name") == "设备已经自动关锁，跳过锁定键" for action in status["actions"])
    assert any(action.get("name") == "BLE Notify 自动关锁上报" for action in status["actions"])


def test_ble_remote_door_owns_unlock_and_lock_commands_and_settles_before_completion(monkeypatch):
    monkeypatch.setattr("automation.physical_runtime.AUTO_LOCK_AFTER_CLOSE_OBSERVATION_SECONDS", 0.01)
    monkeypatch.setattr("automation.physical_runtime.PHYSICAL_CYCLE_SETTLE_SECONDS", 0.01)
    order = []
    mqtt = FakeMqttClient(order)

    class RemoteBleSession(FakeBleSession):
        def write_and_wait(self, frame, timeout):
            if frame.command == 0x06:
                self.current_lock_state = "01" if frame.data == ble_protocol.tlv(0x01, 0x01) else "00"
            result = super().write_and_wait(frame, timeout)
            if frame.command == 0x01:
                result["received"][0]["payload"]["tlv"][0]["valueHex"] = self.current_lock_state
            if frame.command == 0x06:
                value = "1" if frame.data == ble_protocol.tlv(0x01, 0x01) else "0"
                self.emit(protocol.event_report("alarm", "114C27", {"type": 1, "value": value}).payload)
            return result

    fake_ble = RemoteBleSession(order)
    robot = FakeRobot(order, fake_ble)
    session = MqttPasswordDoorSession(
        physical_request(
            scenario="bleRemoteDoor",
            password="",
            ble={"sessionId": "shared", "timeout": 1},
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        ble_factory=lambda _config: fake_ble,
        auto_start=False,
    )

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.workflows == ["开门轨迹", "关门轨迹"]
    assert robot.key_sequences == []
    assert [item[1] for item in order if item[0] == "ble_write"] == [0x06, 0x01, 0x06, 0x01]
    assert status["events"][-1] == {"type": "ble_session", "status": "retained_for_batch"}


def test_ble_remote_door_still_sends_remote_lock_after_device_auto_locks(monkeypatch):
    monkeypatch.setattr("automation.physical_runtime.AUTO_LOCK_AFTER_CLOSE_OBSERVATION_SECONDS", 0.01)
    monkeypatch.setattr("automation.physical_runtime.PHYSICAL_CYCLE_SETTLE_SECONDS", 0.01)
    order = []
    mqtt = FakeMqttClient(order)

    class RemoteBleSession(FakeBleSession):
        def write_and_wait(self, frame, timeout):
            if frame.command == 0x06:
                self.current_lock_state = "01" if frame.data == ble_protocol.tlv(0x01, 0x01) else "00"
            result = super().write_and_wait(frame, timeout)
            if frame.command == 0x01:
                result["received"][0]["payload"]["tlv"][0]["valueHex"] = self.current_lock_state
            if frame.command == 0x06:
                value = "1" if frame.data == ble_protocol.tlv(0x01, 0x01) else "0"
                self.emit(protocol.event_report("alarm", "114C27", {"type": 1, "value": value}).payload)
            return result

    fake_ble = RemoteBleSession(order)
    robot = FakeRobot(order, fake_ble, automatic_lock_report=True)
    session = MqttPasswordDoorSession(
        physical_request(
            scenario="bleRemoteDoor",
            password="",
            ble={"sessionId": "shared", "timeout": 1},
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        ble_factory=lambda _config: fake_ble,
        auto_start=False,
    )

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert [item[1] for item in order if item[0] == "ble_write"] == [0x06, 0x01, 0x06, 0x01, 0x06, 0x01]
    action_names = [item.get("name") for item in status["actions"]]
    assert "BLE Notify 自动关锁上报" in action_names
    assert "BLE 自动关锁后重新远程开锁" in action_names
    assert "BLE 远程关锁" in action_names


def test_ble_one_key_unlock_never_moves_robot_without_successful_ble_reply():
    order = []
    mqtt = FakeMqttClient(order, auto_config=True)
    fake_ble = FakeBleSession(order, one_key_reply=False)
    robot = FakeRobot(order, fake_ble, one_key_digit="3")
    session = MqttPasswordDoorSession(
        physical_request(
            scenario="mqttBleOneKeyUnlock",
            password="",
            physicalDigit="3",
            ble={"scanSn": "114C27", "authKey": "01234567890123456789012345678901", "timeout": 1},
        ),
        mqtt_factory=lambda: mqtt,
        robot=robot,
        ble_factory=lambda _config: fake_ble,
        auto_start=False,
    )

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "BLE_ONE_KEY_UNLOCK_FAILED_REPLY_TIMEOUT"
    assert robot.key_sequences == []
    assert robot.workflows == []
    assert fake_ble.stopped is True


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


def test_password_success_scenario_fails_immediately_on_explicit_access_rejection():
    session, mqtt, robot, _order = build_session(
        password_report_order=("access_failed",),
        failed_access_result=6,
    )
    session.event_timeout = 30

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "PASSWORD_ACCESS_REJECTED"
    assert "result=6" in session.status()["error"]
    assert robot.workflows == []
    assert [published[1]["cmd"] for published in mqtt.published] == ["access"]


def test_open_timeout_scenario_never_moves_door_and_requires_timeout_report():
    session, mqtt, robot, _order = build_session(
        scenario="mqttOpenTimeout",
        password_report_order=("access", "lock_open", "open_timeout"),
    )
    session.open_timeout_seconds = 0

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.workflows == []
    assert robot.key_sequences == [["1", "2", "3", "4", "5", "6", "OK"], ["锁定"]]
    assert [action["name"] for action in status["actions"] if action.get("topic")] == [
        "MQTT 密码通行上报",
        "MQTT 开锁上报",
        "MQTT 开门超时上报",
        "MQTT 关锁上报",
    ]
    assert [published[1]["cmd"] for published in mqtt.published] == ["access", "alarm", "alarm", "alarm"]
    timeout_action = next(action for action in status["actions"] if action["name"] == "MQTT 开门超时上报")
    assert "elapsedSinceUnlockMs" in timeout_action
    assert "elapsedSinceAccessMs" not in timeout_action


def test_open_timeout_wait_uses_unlock_absolute_deadline_instead_of_generic_event_timeout():
    session, _mqtt, _robot, _order = build_session(
        scenario="mqttOpenTimeout",
        password_report_order=("access", "lock_open"),
    )
    session.open_timeout_seconds = 5
    session.event_timeout = 30
    captured = {}

    def wait_for_timeout(_client, **kwargs):
        captured.update(kwargs)
        received_at = max(
            event["receivedAt"]
            for event in session.events
            if event.get("type") == "message" and event.get("payload", {}).get("cmd") == "alarm"
        )
        return {
            "topic": protocol.EVENT_TOPIC,
            "payload": protocol.event_report("alarm", "114C27", {"type": 3}).payload,
            "receivedAt": received_at + 5,
        }

    session._wait_alarm_type_event = wait_for_timeout
    session.run()

    unlock_received_at = next(
        event["receivedAt"]
        for event in session.events
        if event.get("type") == "message"
        and event.get("payload", {}).get("cmd") == "alarm"
        and event.get("payload", {}).get("data", {}).get("type") == 1
    )
    assert session.status()["status"] == "passed"
    assert captured["deadline"] == pytest.approx(unlock_received_at + 6)
    assert captured["timing_expectation"] == "开锁后 5±1 秒内"


def test_alarm_matching_accepts_numeric_string_type_from_device():
    session, _mqtt, _robot, _order = build_session()
    item = {
        "topic": protocol.EVENT_TOPIC,
        "payload": {
            "uuid": "114C27",
            "cmd": "alarm",
            "data": {"type": "0", "value": "1"},
        },
    }

    assert session._alarm_matches(item, 0, "1")
    assert session._alarm_type_matches(item, 0)


def test_physical_session_records_but_does_not_match_retained_events():
    session, _mqtt, _robot, _order = build_session()
    item = {
        "topic": protocol.EVENT_TOPIC,
        "payload": {"uuid": "114C27", "cmd": "alarm", "data": {"type": 1, "value": "1"}},
        "raw": "{}",
        "receivedAt": 1.0,
        "retain": True,
    }

    session._accept_mqtt_item(item)

    assert session.messages.empty()
    assert session.events[-1]["retain"] is True


def test_access_matching_accepts_numeric_strings_and_case_insensitive_uuid():
    session, _mqtt, _robot, _order = build_session()
    success = {
        "topic": protocol.EVENT_TOPIC,
        "payload": {
            "uuid": "114c27",
            "cmd": "access",
            "data": {"type": "0", "code": "123456", "result": "0"},
        },
    }
    rejected = {
        "topic": protocol.EVENT_TOPIC,
        "payload": {
            "uuid": "114c27",
            "cmd": "access",
            "data": {"type": "0", "code": "123456", "result": "6"},
        },
    }

    assert session._access_matches(success)
    assert session._access_failure_matches(rejected)


def test_auto_lock_enabled_closes_without_pressing_lock_key_and_reports_within_one_second():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttAutoLock",
        auto_lock_enabled=1,
        automatic_lock_report=True,
    )
    original_wait_alarm_event = session._wait_alarm_event
    captured_wait = {}

    def tracked_wait_alarm_event(client, **kwargs):
        if kwargs.get("error_code") == "AUTO_LOCK_REPORT_TIMEOUT":
            captured_wait.update(kwargs)
        return original_wait_alarm_event(client, **kwargs)

    session._wait_alarm_event = tracked_wait_alarm_event

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.workflows == ["开门轨迹", "关门轨迹"]
    assert robot.key_sequences == [["1", "2", "3", "4", "5", "6", "OK"]]
    action = next(item for item in status["actions"] if item["name"] == "MQTT 自动关锁上报")
    assert action["autoLockEnabled"] == 1
    assert 0 <= action["elapsedSinceDoorCloseMs"] <= 1000
    assert action["timingSource"] == "deviceEventTime"
    assert action["receivedElapsedSinceDoorCloseMs"] <= 2000
    door_close_received_at = next(
        event["receivedAt"]
        for event in status["events"]
        if event.get("type") == "message"
        and event.get("payload", {}).get("cmd") == "alarm"
        and event.get("payload", {}).get("data") == {"type": 0, "value": "0"}
    )
    assert captured_wait["deadline"] == pytest.approx(door_close_received_at + 2)
    assert "预留 1 秒 MQTT 到达时间" in captured_wait["timing_expectation"]
    assert "关门后约" in status["message"]


def test_auto_lock_disabled_observes_no_lock_then_presses_lock_key():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttAutoLock",
        auto_lock_enabled=0,
        automatic_lock_report=False,
    )
    session.open_timeout_seconds = 0

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.key_sequences == [["1", "2", "3", "4", "5", "6", "OK"], ["锁定"]]
    preflight = next(item for item in _order if item[0] == "preflight")
    assert "锁定" in preflight[1]
    action = next(item for item in status["actions"] if item["name"] == "观察开锁后 1 秒未发生自动关锁")
    assert action["autoLockEnabled"] == 0
    assert action["observationMs"] == 1000
    assert any(item["name"] == "关门后按锁定键" for item in status["actions"])
    assert any(item["name"] == "MQTT 关锁上报" for item in status["actions"])
    assert "随后机械臂点击锁定键并收到关锁上报" in status["message"]


def test_auto_lock_disabled_fails_if_lock_report_arrives_during_observation():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttAutoLock",
        auto_lock_enabled=0,
        automatic_lock_report=True,
    )
    session.open_timeout_seconds = 0

    session.run()
    status = session.status()

    assert status["status"] == "failed"
    assert status["errorCode"] == "AUTO_LOCK_DISABLED_UNEXPECTED_REPORT"
    unexpected = next(item for item in status["actions"] if item["name"] == "MQTT 非预期自动关锁上报")
    assert unexpected["status"] == "failed"
    assert unexpected["payload"]["data"] == {"type": 1, "value": "0"}
    assert robot.key_sequences[-1] == ["锁定"]
    assert status["safetyRecovery"]["attempted"] is True


@pytest.mark.parametrize(
    ("reference", "locked", "expected", "tolerance", "label"),
    [
        (100.0, 101.0, 0.5, 0.5, "1 秒内"),
        (100.0, 109.0, 10.0, 1.0, "10±1 秒"),
        (100.0, 111.0, 10.0, 1.0, "10±1 秒"),
    ],
)
def test_auto_lock_timing_accepts_required_windows(reference, locked, expected, tolerance, label):
    elapsed = validate_auto_lock_timing(
        {"receivedAt": reference},
        {"receivedAt": locked},
        expected,
        tolerance_seconds=tolerance,
        reference_label="参考上报",
        expectation_label=label,
    )

    assert elapsed == locked - reference


def test_auto_lock_timing_uses_device_event_time_when_mqtt_delivery_is_late():
    elapsed = validate_auto_lock_timing(
        {"receivedAt": 100.0, "payload": {"time": 1000}},
        {"receivedAt": 101.8, "payload": {"time": 1001}},
        0.5,
        tolerance_seconds=0.5,
        reference_label="关门上报",
        expectation_label="1 秒内",
    )

    assert elapsed == 1.0


def test_auto_lock_timing_rejects_late_device_event_even_if_mqtt_delivery_is_fast():
    with pytest.raises(PhysicalScenarioError) as captured:
        validate_auto_lock_timing(
            {"receivedAt": 100.0, "payload": {"time": 1000}},
            {"receivedAt": 100.2, "payload": {"time": 1002}},
            0.5,
            tolerance_seconds=0.5,
            reference_label="关门上报",
            expectation_label="1 秒内",
        )

    assert captured.value.code == "AUTO_LOCK_REPORTED_TOO_LATE"


def test_open_timeout_report_arriving_before_lock_open_is_kept_for_next_phase():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttOpenTimeout",
        password_report_order=("access", "open_timeout", "lock_open"),
    )
    session.open_timeout_seconds = 0

    session.run()

    assert session.status()["status"] == "passed"
    assert robot.workflows == []
    assert robot.key_sequences[-1] == ["锁定"]


def test_open_timeout_scenario_requires_lock_closed_report_after_pressing_lock_key():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttOpenTimeout",
        password_report_order=("access", "lock_open", "open_timeout"),
        omitted_reports={"lock_close"},
    )
    session.open_timeout_seconds = 0
    session.event_timeout = 0.01

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "OPEN_TIMEOUT_LOCK_REPORT_TIMEOUT"
    assert robot.key_sequences[-1] == ["锁定"]


def test_early_door_open_report_is_not_discarded_while_waiting_for_password_reports():
    session, _mqtt, robot, _order = build_session(
        omitted_reports={"door_open"},
        password_report_order=("access", "door_open_early", "lock_open"),
    )

    session.run()

    assert session.status()["status"] == "passed"
    assert robot.workflows == ["开门轨迹", "关门轨迹"]


@pytest.mark.parametrize(
    ("configured", "elapsed"),
    [(5.0, 4.0), (5.0, 5.0), (5.0, 6.0), (15.0, 14.0), (15.0, 15.0), (15.0, 16.0)],
)
def test_open_timeout_timing_accepts_one_second_tolerance_from_unlock(configured, elapsed):
    actual = validate_open_timeout_timing(
        {"receivedAt": 100.0},
        {"receivedAt": 100.0 + elapsed},
        configured,
    )

    assert actual == elapsed


@pytest.mark.parametrize(
    ("elapsed", "error_code"),
    [
        (3.999, "OPEN_TIMEOUT_REPORTED_TOO_EARLY"),
        (6.001, "OPEN_TIMEOUT_REPORTED_TOO_LATE"),
    ],
)
def test_open_timeout_timing_rejects_more_than_one_second_error_from_unlock(elapsed, error_code):
    with pytest.raises(PhysicalScenarioError) as captured:
        validate_open_timeout_timing(
            {"receivedAt": 100.0},
            {"receivedAt": 100.0 + elapsed},
            5.0,
        )

    assert captured.value.code == error_code
    assert "开锁后 5±1 秒" in str(captured.value)


def test_open_timeout_timing_requires_unlock_timestamp():
    with pytest.raises(PhysicalScenarioError) as captured:
        validate_open_timeout_timing({}, {"receivedAt": 105.0}, 5.0)

    assert captured.value.code == "OPEN_TIMEOUT_TIMESTAMP_MISSING"


def test_open_timeout_scenario_fails_when_timeout_alarm_is_missing():
    session, _mqtt, robot, _order = build_session(scenario="mqttOpenTimeout")
    session.event_timeout = 0.01
    session.open_timeout_seconds = 0

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "OPEN_TIMEOUT_REPORT_TIMEOUT"
    assert "开锁后 0±1 秒内" in session.status()["error"]
    assert "30 秒" not in session.status()["error"]
    assert robot.workflows == []


def test_auto_lock_scenario_fails_when_lock_report_is_missing():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttAutoLock",
        auto_lock_enabled=1,
        omitted_reports={"automatic_lock"},
    )
    session.event_timeout = 0.01

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "AUTO_LOCK_REPORT_TIMEOUT"
    assert "关门后 1 秒内" in session.status()["error"]
    assert robot.key_sequences[0] == ["1", "2", "3", "4", "5", "6", "OK"]


@pytest.mark.parametrize(
    ("locked_at", "error_code"),
    [
        (108.999, "AUTO_LOCK_REPORTED_TOO_EARLY"),
        (111.001, "AUTO_LOCK_REPORTED_TOO_LATE"),
    ],
)
def test_auto_lock_timing_rejects_reports_outside_open_timeout_window(locked_at, error_code):
    with pytest.raises(PhysicalScenarioError) as captured:
        validate_auto_lock_timing(
            {"receivedAt": 100.0},
            {"receivedAt": locked_at},
            10.0,
            tolerance_seconds=1.0,
            reference_label="开锁上报",
            expectation_label="10±1 秒",
        )

    assert captured.value.code == error_code


def test_keyboard_disabled_scenario_passes_only_when_no_device_report_arrives():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttPasswordSilent",
        omitted_reports={"access", "lock_open"},
        silence_policy="all",
    )
    session.silence_timeout = 0.01

    session.run()

    assert session.status()["status"] == "passed"
    assert robot.workflows == []
    assert "未产生任何通行或告警上报" in session.status()["message"]


def test_keyboard_disabled_scenario_fails_if_any_access_report_arrives():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttPasswordSilent",
        omitted_reports={"lock_open"},
        silence_policy="all",
    )
    session.silence_timeout = 0.01

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "KEYBOARD_DISABLED_REPORT_RECEIVED"
    assert robot.workflows == []


@pytest.mark.parametrize("failed_access_result", [1, 2, 7])
def test_deleted_password_scenario_accepts_every_nonzero_access_result(failed_access_result):
    session, mqtt, robot, _order = build_session(
        scenario="mqttPasswordRejected",
        password_report_order=("access_failed",),
        failed_access_result=failed_access_result,
    )

    session.run()

    assert session.status()["status"] == "passed"
    assert "收到匹配的通行失败上报" in session.status()["message"]
    report = next(action for action in session.status()["actions"] if action["name"] == "MQTT 已删除密码通行失败上报")
    assert report["payload"]["data"] == {
        "type": 0,
        "code": "123456",
        "time": 1780000000,
        "result": failed_access_result,
    }
    assert mqtt.published[-1][1]["cmd"] == "access"
    assert robot.workflows == []


def test_permission_rule_rejection_uses_generic_boundary_report_labels():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttPasswordRejected",
        password_report_order=("access_failed",),
        rejection_reason="三次可用次数已经耗尽",
    )

    session.run()

    assert session.status()["status"] == "passed"
    assert "三次可用次数已经耗尽" in session.status()["message"]
    assert any(action["name"] == "MQTT 权限限制通行失败上报" for action in session.status()["actions"])
    assert robot.workflows == []


def test_permission_rule_rejection_fails_if_restricted_password_still_succeeds():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttPasswordRejected",
        password_report_order=("access", "lock_open"),
        rejection_reason="当前时间不在生效时间内",
    )

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "PERMISSION_RESTRICTION_BYPASSED"
    assert "当前时间不在生效时间内" in session.status()["message"]
    assert robot.workflows == []


def test_deleted_password_scenario_fails_without_failed_access_report():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttPasswordRejected",
        password_report_order=(),
    )
    session.event_timeout = 0.01

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "DELETED_PASSWORD_FAILURE_REPORT_TIMEOUT"
    assert robot.workflows == []


def test_deleted_password_scenario_ignores_failure_for_a_different_password():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttPasswordRejected",
        emitted_password="999999",
        password_report_order=("access_failed",),
    )
    session.event_timeout = 0.01

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "DELETED_PASSWORD_FAILURE_REPORT_TIMEOUT"
    assert robot.workflows == []


def test_deleted_password_scenario_fails_if_password_still_succeeds():
    session, _mqtt, robot, _order = build_session(
        scenario="mqttPasswordRejected",
        password_report_order=("access", "lock_open"),
    )

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == "DELETED_PASSWORD_STILL_VALID"
    assert robot.workflows == []


def test_remote_door_scenario_owns_both_commands_and_full_physical_sequence():
    session, mqtt, robot, order = build_session(
        scenario="mqttRemoteDoor",
        auto_control=True,
    )

    session.run()
    status = session.status()

    assert status["status"] == "passed"
    assert robot.key_sequences == []
    assert robot.workflows == ["开门轨迹", "关门轨迹"]
    assert ("subscribe", protocol.CMD_REPLY_TOPIC) in order
    commands = [
        item[1]["data"]["command"]
        for item in mqtt.published
        if item[0] == protocol.command_topic("114C27")
    ]
    assert commands == [1, 2]
    assert [action["name"] for action in status["actions"]] == [
        "机械臂预检",
        "发送远程开门",
        "MQTT 开锁上报",
        "开门轨迹",
        "MQTT 开门上报",
        "关门轨迹",
        "MQTT 关门上报",
        "发送远程关门",
        "MQTT 关锁上报",
    ]
    control_actions = [action for action in status["actions"] if action.get("kind") == "mqttSend"]
    assert len(control_actions) == 2
    for action in control_actions:
        assert action["status"] == "passed"
        assert len(action["received"]) == 1
        request_serial = action["payload"]["serialNo"]
        reply_serial = action["received"][0]["payload"]["serialNo"]
        assert len(request_serial) == 16
        assert len(reply_serial) == 10
        assert request_serial.startswith(reply_serial)


@pytest.mark.parametrize(
    ("omitted_report", "error_code", "expected_workflows", "expected_commands", "recovery_expected"),
    [
        ("remote_open_reply", "REMOTE_CONTROL_REPLY_TIMEOUT", [], [1], False),
        ("lock_open", "REMOTE_LOCK_REPORT_TIMEOUT", [], [1], False),
        ("door_open", "DOOR_OPEN_REPORT_TIMEOUT", ["开门轨迹", "关门轨迹"], [1], True),
        ("door_close", "DOOR_CLOSE_REPORT_TIMEOUT", ["开门轨迹", "关门轨迹", "关门轨迹"], [1], True),
        ("remote_close_reply", "REMOTE_CONTROL_REPLY_TIMEOUT", ["开门轨迹", "关门轨迹", "关门轨迹"], [1, 2], True),
        ("lock_close", "REMOTE_LOCK_REPORT_TIMEOUT", ["开门轨迹", "关门轨迹", "关门轨迹"], [1, 2], True),
    ],
)
def test_remote_door_missing_report_stops_at_corresponding_stage(
    omitted_report,
    error_code,
    expected_workflows,
    expected_commands,
    recovery_expected,
):
    session, mqtt, robot, _order = build_session(
        scenario="mqttRemoteDoor",
        auto_control=True,
        omitted_reports={omitted_report},
    )
    session.event_timeout = 0.01

    session.run()

    assert session.status()["status"] == "failed"
    assert session.status()["errorCode"] == error_code
    assert robot.workflows == expected_workflows
    assert session.status()["safetyRecovery"]["attempted"] is recovery_expected
    if recovery_expected:
        assert ["锁定"] in robot.key_sequences
    assert [
        item[1]["data"]["command"]
        for item in mqtt.published
        if item[0] == protocol.command_topic("114C27")
    ] == expected_commands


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
        ("door_open", "DOOR_OPEN_REPORT_TIMEOUT", "door_open_report", ["开门轨迹", "关门轨迹"], 2),
        ("door_close", "DOOR_CLOSE_REPORT_TIMEOUT", "door_close_report", ["开门轨迹", "关门轨迹", "关门轨迹"], 2),
        ("lock_close", "LOCK_CLOSE_REPORT_TIMEOUT", "door_lock_report", ["开门轨迹", "关门轨迹", "关门轨迹"], 3),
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
    assert status["safetyRecovery"]["attempted"] is (omitted_report != "lock_open")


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
    assert robot.workflows == ["开门轨迹", "关门轨迹"]
    assert robot.key_sequences[-1] == ["锁定"]
    assert status["safetyRecovery"]["status"] == "passed"


def test_lock_key_failure_is_classified_after_close():
    lock_error = PhysicalScenarioError("ROBOT_ACTION_FAILED", "锁定键没有按到", "按键 1/1")
    session, _mqtt, robot, _order = build_session(lock_error=lock_error)

    session.run()
    status = session.status()

    assert status["status"] == "failed"
    assert status["phase"] == "door_lock"
    assert status["errorCode"] == "LOCK_KEY_FAILED"
    assert robot.workflows == ["开门轨迹", "关门轨迹", "关门轨迹"]
    assert robot.key_sequences[-2:] == [["锁定"], ["锁定"]]
    assert status["safetyRecovery"]["status"] == "failed"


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


def test_robot_preflight_reports_unsynchronized_coordinates_before_motion(monkeypatch):
    client = RobotHttpClient({})
    monkeypatch.setattr(client, "state", lambda: {"connected": True, "synced": False, "coordinate": None})

    with pytest.raises(PhysicalScenarioError) as captured:
        client.preflight(["1", "OK"], [])

    assert captured.value.code == "ROBOT_NOT_SYNCED"
    assert captured.value.phase == "preflight"
    assert str(captured.value) == "机械臂尚未读取并同步坐标"


def test_split_keypad_cases_have_only_robot_label_and_are_not_selected_by_default():
    cases = {
        "insertPermission.password.physical": "123456",
        "insertPermission.password.physical.789000": "789000",
    }
    listed = {item["id"]: item for item in list_cases()}

    for case_id, password in cases.items():
        assert COMMAND_PRESETS[case_id]["data"] == {"type": 0, "code": password, "repeat": 0}
        assert COMMAND_PRESETS[case_id]["physicalScenario"] == "mqttPasswordDoor"
        assert COMMAND_PRESETS[case_id]["physicalPasswords"] == [password]
        assert case_id not in DANGEROUS_PRESETS
        assert listed[case_id]["dangerous"] is False
        assert listed[case_id]["defaultSelected"] is False
        assert listed[case_id]["physicalScenario"] == "mqttPasswordDoor"
        assert listed[case_id]["physicalPasswords"] == [password]

    assert set("".join(cases.values())) == set("0123456789")


def test_physical_case_titles_rely_on_robot_badge():
    physical_cases = [item for item in list_cases() if item["physicalScenario"]]

    assert physical_cases
    assert all("机械臂" not in item["title"] for item in physical_cases)
    assert all("闭环" not in item["title"] for item in physical_cases)
    assert {item["title"] for item in physical_cases if item["id"].startswith("insertPermission.password.physical")} == {
        "新增密码 123456",
        "新增密码 789000",
    }


def test_additional_mqtt_physical_closures_have_only_robot_label_and_are_not_default_selected():
    listed = {item["id"]: item for item in list_cases()}
    expected = {
        "insertPermission.password.physical.789000": "mqttPasswordDoor",
        "setConfig.autoLockOn.physical": "mqttAutoLock",
        "setConfig.autoLockOff.physical": "mqttAutoLock",
        "setConfig.openTimeout.physical": "mqttOpenTimeout",
        "setConfig.openTimeout15.physical": "mqttOpenTimeout",
        "setConfig.keyboard.physical": "mqttPasswordDoor",
        "setConfig.keyboardOff.physical": "mqttPasswordSilent",
        "insertPermission.password.effectiveTime.physical": "mqttPasswordDoor",
        "insertPermission.password.effectiveTime.outside.physical": "mqttPasswordDoor",
        "insertPermission.password.count.physical": "mqttPasswordDoor",
        "insertPermission.password.period.physical": "mqttPasswordDoor",
        "insertPermission.password.period.outside.physical": "mqttPasswordDoor",
        "insertPermission.password.period2.physical": "mqttPasswordDoor",
        "insertPermission.password.period2.outside.physical": "mqttPasswordDoor",
        "insertPermission.password.period3.physical": "mqttPasswordDoor",
        "insertPermission.password.period3.outside.physical": "mqttPasswordDoor",
        "insertPermission.password.week.physical": "mqttPasswordDoor",
        "insertPermission.password.week.outside.physical": "mqttPasswordDoor",
        "insertPermission.password.combined.physical": "mqttPasswordDoor",
        "delPermission.password.physical": "mqttPasswordRejected",
        "control.open.physical": "mqttRemoteDoor",
    }

    for case_id, scenario in expected.items():
        assert COMMAND_PRESETS[case_id]["physicalScenario"] == scenario
        assert case_id not in DANGEROUS_PRESETS
        assert listed[case_id]["dangerous"] is False
        assert listed[case_id]["defaultSelected"] is False

    assert COMMAND_PRESETS["setConfig.openTimeout.physical"]["data"] == {"doorInfo": {"openTimeout": 5}}
    assert COMMAND_PRESETS["setConfig.openTimeout15.physical"]["data"] == {"doorInfo": {"openTimeout": 15}}
    assert COMMAND_PRESETS["setConfig.autoLockOn.physical"]["data"] == {"doorInfo": {"lock": 1, "openTimeout": 10}}
    assert COMMAND_PRESETS["setConfig.autoLockOff.physical"]["data"] == {"doorInfo": {"lock": 0, "openTimeout": 10}}
    assert "physicalConfigKeys" not in COMMAND_PRESETS["setConfig.autoLockOn.physical"]
    assert "physicalConfigKeys" not in COMMAND_PRESETS["setConfig.autoLockOff.physical"]
    assert COMMAND_PRESETS["setConfig.keyboard.physical"]["data"] == {"doorInfo": {"keyboard": 1}}
    assert COMMAND_PRESETS["setConfig.keyboardOff.physical"]["silencePolicy"] == "all"
    assert "silencePolicy" not in COMMAND_PRESETS["delPermission.password.physical"]
    assert COMMAND_PRESETS["control.open.physical"]["data"] == {"command": 1}
    assert not any(case_id.startswith("setConfig.unlock.physical.digit") for case_id in COMMAND_PRESETS)
    assert listed["setConfig.unlock"]["suites"] == [MQTT_SUITE_PROTOCOL, MQTT_SUITE_FULL]
    assert listed["setConfig.unlockOff"]["suites"] == [MQTT_SUITE_PROTOCOL, MQTT_SUITE_FULL]

    periodic_ids = {
        "insertPermission.password.effectiveTime.physical": ("effectiveTime", "valid", "insertPermission.password.effectiveTime"),
        "insertPermission.password.effectiveTime.outside.physical": ("effectiveTime", "invalid", "insertPermission.password.effectiveTime"),
        "insertPermission.password.count.physical": ("count", "all", "insertPermission.password.count"),
        "insertPermission.password.period.physical": ("period1", "valid", "insertPermission.password.period"),
        "insertPermission.password.period.outside.physical": ("period1", "invalid", "insertPermission.password.period"),
        "insertPermission.password.period2.physical": ("period2", "valid", "insertPermission.password.period2"),
        "insertPermission.password.period2.outside.physical": ("period2", "invalid", "insertPermission.password.period2"),
        "insertPermission.password.period3.physical": ("period3", "valid", "insertPermission.password.period3"),
        "insertPermission.password.period3.outside.physical": ("period3", "invalid", "insertPermission.password.period3"),
        "insertPermission.password.week.physical": ("week", "valid", "insertPermission.password.week"),
        "insertPermission.password.week.outside.physical": ("week", "invalid", "insertPermission.password.week"),
        "insertPermission.password.combined.physical": ("combined", "all", "insertPermission.password.combined"),
    }
    for case_id, (kind, boundary, source_id) in periodic_ids.items():
        assert COMMAND_PRESETS[case_id]["physicalPermissionKind"] == kind
        assert COMMAND_PRESETS[case_id]["physicalPermissionBoundary"] == boundary
        assert COMMAND_PRESETS[case_id]["data"] == COMMAND_PRESETS[source_id]["data"]
        assert COMMAND_PRESETS[case_id]["physicalPasswords"] == [COMMAND_PRESETS[source_id]["data"]["code"]]
        assert listed[case_id]["physicalPermissionKind"] == kind
        assert listed[case_id]["physicalPermissionBoundary"] == boundary


def test_mqtt_protocol_and_full_flow_suites_replace_duplicate_happy_paths():
    listed = {item["id"]: item for item in list_cases()}
    physical_ids = set(MQTT_FULL_FLOW_REPLACEMENTS)

    for case_id in physical_ids:
        assert listed[case_id]["suites"] == [MQTT_SUITE_FULL]
        assert set(listed[case_id]["replaces"]) == MQTT_FULL_FLOW_REPLACEMENTS[case_id]

    for replaced_ids in MQTT_FULL_FLOW_REPLACEMENTS.values():
        for case_id in replaced_ids:
            assert listed[case_id]["suites"] == [MQTT_SUITE_PROTOCOL]

    assert listed["getConfig"]["suites"] == [MQTT_SUITE_PROTOCOL, MQTT_SUITE_FULL]
    assert listed["control.invalidCommand"]["suites"] == [MQTT_SUITE_PROTOCOL, MQTT_SUITE_FULL]
    assert listed["control.open"]["suites"] == [MQTT_SUITE_PROTOCOL]
    assert listed["control.close"]["suites"] == [MQTT_SUITE_PROTOCOL]
    assert listed["control.open.physical"]["suites"] == [MQTT_SUITE_FULL]

    command_cases = [item for item in listed.values() if item["direction"] == "command"]
    protocol_cases = [item for item in command_cases if MQTT_SUITE_PROTOCOL in item["suites"]]
    full_cases = [item for item in command_cases if MQTT_SUITE_FULL in item["suites"]]
    assert len(protocol_cases) == 104
    assert len(full_cases) == 110
    assert sum(bool(item["physicalScenario"]) for item in full_cases) == 22


def test_time_permission_cases_alternate_valid_and_invalid_keyboard_attempts():
    listed = {item["id"]: item for item in list_cases()}
    pairs = [
        ("insertPermission.password.effectiveTime.physical", "insertPermission.password.effectiveTime.outside.physical"),
        ("insertPermission.password.period.physical", "insertPermission.password.period.outside.physical"),
        ("insertPermission.password.period2.physical", "insertPermission.password.period2.outside.physical"),
        ("insertPermission.password.period3.physical", "insertPermission.password.period3.outside.physical"),
        ("insertPermission.password.week.physical", "insertPermission.password.week.outside.physical"),
    ]

    for valid_id, invalid_id in pairs:
        assert listed[valid_id]["physicalPermissionBoundary"] == "valid"
        assert listed[invalid_id]["physicalPermissionBoundary"] == "invalid"
        assert listed[valid_id]["runOrder"] < listed[invalid_id]["runOrder"]

    ordered = sorted(
        [case_id for pair in pairs for case_id in pair],
        key=lambda case_id: listed[case_id]["runOrder"],
    )
    assert [listed[case_id]["physicalPermissionBoundary"] for case_id in ordered] == [
        "valid", "invalid", "valid", "invalid", "valid", "invalid", "valid", "invalid", "valid", "invalid",
    ]


def test_physical_runtime_stays_out_of_http_entrypoint():
    runner = (ROOT / "mqtt_visual_runner.py").read_text(encoding="utf-8")

    assert "from automation.physical_runtime import" in runner
    assert "class RobotHttpClient" not in runner
    assert "class MqttPasswordDoorSession" not in runner
    assert "/api/physical/mqtt/password-door/start" in runner
    assert "/api/physical/mqtt/start" in runner
    assert "/api/physical/mqtt/listener/start" in runner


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
    assert 'id="robotPreflightAlert"' in index
    assert 'role="alert"' in index
    assert 'await runMqttPasswordDoorCoverage(request)' in app
    assert 'await runSingleMqttPhysicalCoverage(request)' in app
    assert 'result.restorations.push(...await runMqttPhysicalCleanup(request))' in app
    assert 'runMqttPasswordDoorScenario(physicalRequest)' in app
    assert 'postJson("/api/physical/mqtt/start"' in app
    assert 'postJson("/api/physical/mqtt/listener/start"' in app
    assert "await ensureSharedPhysicalMqttListener(commandIds)" in app
    assert "physicalPermissionValidationPlan," in app
    assert "await prepareMqttPhysicalPermissionPlan(request, buildUrl, runUrl, preparations)" in app
    assert "await runMqttPermissionRuleCoverage(request)" in app
    assert 'kind: "permissionMatches"' in app
    assert "runMqttPermissionReconfiguration(request, configuration)" in app
    assert 'runMqttPhysicalConfigRestoration(request)' in app
    assert 'insertAndVerifyPhysicalPassword(request, password)' in app
    assert 'buildPhysicalMqttRequest(request, "delPermission", { type, code })' in app
    assert "physicalPasswordPreflightPlan(" in app
    assert "await runPhysicalPasswordPreflight(request, buildUrl, runUrl, preparations)" in app
    assert "await executeMqttPreparationStep(" in app
    assert "runMqttReadOnlyStepWithRetry(step.request, label)" in app
    assert "const query = { ...plan.query, page }" in app
    assert 'kind: "physicalPasswordPreflightDelete"' in app
    assert "if (!deletions.length)" in app
    assert 'kind: "permissionNotContains"' in app
    assert 'await postJson("/api/physical/stop"' in app
    assert 'postJsonWithRetry(' in app
    assert 'attempts: 31' in app
    assert '本地自动化服务暂时无响应，正在恢复机械臂状态轮询' in app
    assert 'record.message = String(record?.message' in app
    assert 'current.safetyRecovery.status !== "passed"' in app
    assert "机械臂安全恢复未完整确认，已停止后续测试" in app
    assert "showRobotPreflightFailure(current)" in app
    assert "机械臂未动作" in app


def test_new_results_do_not_steal_manual_detail_selection_or_scroll_to_top():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert "function appendResultRecord(record)" in app
    assert app.count("state.selectedRecordId = record.id;") == 1
    assert "scrollTop: true" not in app
    assert "appendResultRecord(record);" in app


def test_configuration_physical_cases_share_one_batch_credential_environment():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    for case_id in {
        "setConfig.autoLockOn.physical",
        "setConfig.autoLockOff.physical",
        "setConfig.openTimeout.physical",
        "setConfig.openTimeout15.physical",
        "setConfig.keyboard.physical",
        "setConfig.keyboardOff.physical",
    }:
        assert f'"{case_id}"' in app
    assert "createSharedPhysicalCredentialBatch(commandIds)" in app
    assert 'state.mqttSuite !== "full"' in app
    assert "sharedPhysicalCredentialWindow(" in app
    assert "resolveCaseExecutionPlan(uniqueIds, state.cases" in app
    assert "orderMqttFullFlowCaseIds(" in app
    assert 'const MQTT_TERMINAL_CASE_ORDER = Object.freeze(["control.reboot", "control.reset"]);' in app
    assert "request.preparesSharedPhysicalCredential || request.usesSharedPhysicalCredential" in app
    assert "isSharedPhysicalCredentialCleanupBoundary(id, sharedPhysicalBatch)" in app
    assert "prepareSharedPhysicalCredentialBatch(request, buildUrl, runUrl, preparations, sharedPhysicalBatch)" in app
    assert "复用配置设置共享测试密码" in app
    assert "!request.usesSharedPhysicalCredential" in app
    assert "cleanupSharedPhysicalCredentialBatch(sharedPhysicalBatch)" in app
    assert "batch.cleanupCompleted" in app
    assert "sharedPhysicalCredentialPlan(entries, batch.password, batch.permissionType)" in app
    assert "配置设置完成：删除共享测试密码" in app
    assert "配置设置完成：查询确认共享测试密码" in app
    assert "恢复配置设置执行前原权限" in app


def test_open_timeout_physical_cases_use_case_data_without_page_override():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert 'id="robotOpenTimeoutTestSeconds"' not in index
    assert "physicalOpenTimeoutSeconds" not in app
    assert "physicalEventTimeoutSeconds(preset, data)" in app
    assert "openTimeout + 2" in app
    assert COMMAND_PRESETS["setConfig.openTimeout.physical"]["data"]["doorInfo"]["openTimeout"] == 5
    assert COMMAND_PRESETS["setConfig.openTimeout15.physical"]["data"]["doorInfo"]["openTimeout"] == 15


def test_ble_physical_page_reuses_current_authenticated_session():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert 'id="physicalBleAddress"' not in index
    assert 'id="physicalBleSearchSn"' not in index
    assert 'id="physicalBleAuthKey"' not in index
    assert "sessionId: state.bleSessionId" in app
    assert "scanSn: String(device?.sn || fields.uuid.value || \"\").trim()" in app
    assert 'targetLabel: "设备 UUID"' in app
    assert "physicalBleSessionId" not in app
    assert "ensurePhysicalBleBatchSession" not in app
    assert "buildConnectedPhysicalBleConfig()" in app
    assert 'eventTransport: preset.physicalScenario ? "ble" : ""' in app
    assert "physicalBle: preset.physicalScenario ? buildConnectedPhysicalBleConfig() : null" in app
    assert 'if (state.protocol === "ble") return;' in app
    assert 'eventTransport: request.eventTransport || "mqtt"' in app


def test_frontend_exposes_protocol_and_full_flow_suites_for_mqtt_and_ble():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    for field_id in {
        "automationSuiteSwitch",
        "protocolSuite",
        "fullSuite",
        "suiteDescription",
        "robotConfigGroup",
        "commandPanelTitle",
        "commandPanelDescription",
    }:
        assert f'id="{field_id}"' in index
    assert "MQTT 纯协议自动化" in index
    assert "MQTT 全流程自动化" in index
    assert 'mqttSuite: "protocol"' in app
    assert 'bleSuite: "protocol"' in app
    assert 'id="protocolSuite" class="active"' in index
    assert "执行 MQTT 纯协议测试，不调用机械臂" in index
    assert "function switchAutomationSuite(suite)" in app
    assert "function caseSupportsActiveSuite(item)" in app
    assert "function activeSuite()" in app
    assert "function suiteLabel(" in app
    assert 'fields.robotConfigGroup.classList.toggle("hidden"' in app
