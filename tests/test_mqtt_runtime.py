from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import mqtt_protocol as protocol
from automation import mqtt_runtime


class PublishInfo:
    def wait_for_publish(self, timeout=None):
        return None


class FakeClient:
    instances = []

    def __init__(self, *args, **kwargs):
        self.on_connect = None
        self.on_disconnect = None
        self.on_subscribe = None
        self.on_message = None
        self.publish_hook = None
        self.mid = 0
        self.subscriptions = []
        self.subscription_qos = []
        self.publish_qos = []
        self.actions = []
        self.disconnected = False
        self.__class__.instances.append(self)

    def username_pw_set(self, username, password):
        return None

    def connect(self, host, port, keepalive=30):
        self.actions.append("connect")
        self.on_connect(self, None, None, 0)

    def subscribe(self, topic, qos=0):
        self.mid += 1
        mid = self.mid
        self.subscriptions.append(topic)
        self.subscription_qos.append(qos)
        self.actions.append(f"subscribe:{topic}")
        self.on_subscribe(self, None, mid, [], None)
        self.actions.append(f"suback:{topic}")
        return 0, mid

    def loop_start(self):
        self.actions.append("loop_start")

    def loop_stop(self):
        self.actions.append("loop_stop")

    def disconnect(self):
        self.disconnected = True
        self.actions.append("disconnect")

    def publish(self, topic, payload, qos=0):
        message = json.loads(payload)
        self.actions.append(f"publish:{message['cmd']}")
        self.publish_qos.append(qos)
        if self.publish_hook:
            self.publish_hook(self, topic, message)
        return PublishInfo()

    def emit(self, topic, payload, *, retain=False):
        self.on_message(
            self,
            None,
            SimpleNamespace(
                topic=topic,
                payload=json.dumps(payload).encode("utf-8"),
                retain=retain,
            ),
        )


FAKE_MQTT = SimpleNamespace(
    CallbackAPIVersion=SimpleNamespace(VERSION2=2),
    Client=FakeClient,
)


def request_payload(**overrides):
    request = {
        "uuid": "114C27",
        "direction": "command",
        "cmd": "getConfig",
        "data": "sysInfo",
        "timeout": 0.2,
        "broker": {"host": "127.0.0.1", "port": 1883},
    }
    request.update(overrides)
    return request


def successful_reply(client, topic, message):
    client.emit(
        protocol.CMD_REPLY_TOPIC,
        {
            "serialNo": message["serialNo"],
            "uuid": message["uuid"],
            "cmd": message["cmd"],
            "code": protocol.SUCCESS_CODE,
        },
    )


def test_batch_session_waits_for_both_subacks_and_reuses_one_client():
    FakeClient.instances.clear()
    started = mqtt_runtime.start_mqtt_batch_session(request_payload(), FAKE_MQTT)
    session_id = started["sessionId"]
    client = FakeClient.instances[0]
    client.publish_hook = successful_reply

    for _ in range(2):
        request = request_payload(mqttSessionId=session_id)
        message = protocol.cmd_request(request["cmd"], request["uuid"], request["data"])
        result = mqtt_runtime.run_mqtt_case(request, message, FAKE_MQTT)
        assert mqtt_runtime.command_reply_succeeded(result["received"], message.payload["serialNo"])

    first_publish = next(index for index, action in enumerate(client.actions) if action.startswith("publish:"))
    subacks = [index for index, action in enumerate(client.actions) if action.startswith("suback:")]
    assert len(subacks) == 2
    assert max(subacks) < first_publish
    assert len(FakeClient.instances) == 1
    assert client.subscription_qos == [mqtt_runtime.MQTT_REPLY_SUBSCRIPTION_QOS] * 2
    assert client.publish_qos == [mqtt_runtime.MQTT_COMMAND_QOS] * 2
    stopped = mqtt_runtime.stop_mqtt_batch_session({"sessionId": session_id})
    assert stopped["stopped"] is True
    assert client.disconnected is True
    assert session_id not in mqtt_runtime.MQTT_BATCH_SESSIONS


def test_upgrade_connect_timeout_restarts_after_success_alarm():
    FakeClient.instances.clear()
    started = mqtt_runtime.start_mqtt_batch_session(request_payload(), FAKE_MQTT)
    session_id = started["sessionId"]
    client = FakeClient.instances[0]

    def publish_upgrade(client, topic, message):
        successful_reply(client, topic, message)
        threading.Timer(
            0.06,
            lambda: client.emit(
                protocol.EVENT_TOPIC,
                {
                    "uuid": message["uuid"],
                    "cmd": "alarm",
                    "data": {"type": 5, "value": "1"},
                },
            ),
        ).start()
        threading.Timer(
            0.12,
            lambda: client.emit(
                protocol.EVENT_TOPIC,
                {
                    "uuid": message["uuid"],
                    "cmd": "connect",
                    "data": {"clientId": "device"},
                },
            ),
        ).start()

    client.publish_hook = publish_upgrade
    request = request_payload(
        mqttSessionId=session_id,
        cmd="upgradeFirmware",
        data={"type": 0, "url": "http://example.com/fw.bin", "md5": "0" * 32},
        eventTimeout=0.08,
        waitForEvents=[
            {"cmd": "alarm", "data": {"type": 5, "value": "1"}},
            {"cmd": "connect"},
        ],
    )
    message = protocol.cmd_request(request["cmd"], request["uuid"], request["data"])
    result = mqtt_runtime.run_mqtt_case(request, message, FAKE_MQTT)

    assert mqtt_runtime.contains_expected_events(
        result["received"],
        request["uuid"],
        request["waitForEvents"],
    )
    assert result["elapsedMs"] >= 100
    mqtt_runtime.stop_mqtt_batch_session({"sessionId": session_id})


def test_upgrade_failure_alarm_stops_waiting_for_connect_immediately():
    FakeClient.instances.clear()
    started = mqtt_runtime.start_mqtt_batch_session(request_payload(), FAKE_MQTT)
    session_id = started["sessionId"]
    client = FakeClient.instances[0]

    def publish_upgrade_failure(client, topic, message):
        successful_reply(client, topic, message)
        threading.Timer(
            0.02,
            lambda: client.emit(
                protocol.EVENT_TOPIC,
                {
                    "uuid": message["uuid"],
                    "cmd": "alarm",
                    "data": {"type": 5, "value": "0"},
                },
            ),
        ).start()

    client.publish_hook = publish_upgrade_failure
    request = request_payload(
        mqttSessionId=session_id,
        cmd="upgradeFirmware",
        data={"type": 2, "url": "https://example.com/fw.bin", "md5": "0" * 32},
        eventTimeout=1,
        waitForEvent={"cmd": "connect"},
    )
    message = protocol.cmd_request(request["cmd"], request["uuid"], request["data"])
    result = mqtt_runtime.run_mqtt_case(request, message, FAKE_MQTT)

    assert result["elapsedMs"] < 500
    assert result["upgradeFailure"]["payload"]["data"] == {"type": 5, "value": "0"}
    assert mqtt_runtime.is_upgrade_failure_event(result["upgradeFailure"], request["uuid"])
    mqtt_runtime.stop_mqtt_batch_session({"sessionId": session_id})


def test_late_reply_is_visible_but_cannot_satisfy_next_serial():
    FakeClient.instances.clear()
    started = mqtt_runtime.start_mqtt_batch_session(request_payload(), FAKE_MQTT)
    session_id = started["sessionId"]
    client = FakeClient.instances[0]
    first_message = None

    def publish_with_late_first_reply(client, topic, message):
        nonlocal first_message
        if first_message is None:
            first_message = message
            return
        client.emit(
            protocol.CMD_REPLY_TOPIC,
            {
                "serialNo": first_message["serialNo"],
                "uuid": first_message["uuid"],
                "cmd": first_message["cmd"],
                "code": protocol.SUCCESS_CODE,
            },
        )
        successful_reply(client, topic, message)

    client.publish_hook = publish_with_late_first_reply
    first_request = request_payload(mqttSessionId=session_id, timeout=0.03, replyGrace=0)
    first = protocol.cmd_request(first_request["cmd"], first_request["uuid"], first_request["data"])
    first_result = mqtt_runtime.run_mqtt_case(first_request, first, FAKE_MQTT)
    assert not mqtt_runtime.command_reply_succeeded(first_result["received"], first.payload["serialNo"])

    second_request = request_payload(mqttSessionId=session_id)
    second = protocol.cmd_request(second_request["cmd"], second_request["uuid"], second_request["data"])
    second_result = mqtt_runtime.run_mqtt_case(second_request, second, FAKE_MQTT)
    serials = [item["payload"]["serialNo"] for item in second_result["received"]]
    assert first.payload["serialNo"] in serials
    assert second.payload["serialNo"] in serials
    assert mqtt_runtime.command_reply_succeeded(second_result["received"], second.payload["serialNo"])
    mqtt_runtime.stop_mqtt_batch_session({"sessionId": session_id})


def test_late_reply_within_grace_is_kept_in_original_case():
    FakeClient.instances.clear()
    started = mqtt_runtime.start_mqtt_batch_session(request_payload(), FAKE_MQTT)
    session_id = started["sessionId"]
    client = FakeClient.instances[0]

    def publish_late_reply(client, topic, message):
        threading.Timer(
            0.15,
            lambda: successful_reply(client, topic, message),
        ).start()

    client.publish_hook = publish_late_reply
    request = request_payload(
        mqttSessionId=session_id,
        timeout=0.1,
        replyGrace=0.1,
    )
    message = protocol.cmd_request(request["cmd"], request["uuid"], request["data"])
    result = mqtt_runtime.run_mqtt_case(request, message, FAKE_MQTT)

    assert mqtt_runtime.command_reply_succeeded(result["received"], message.payload["serialNo"])
    assert result["lateReplyRecovered"] is True
    assert result["replyGraceMs"] == 100
    mqtt_runtime.stop_mqtt_batch_session({"sessionId": session_id})


def test_concurrent_queries_match_reversed_replies_without_crossing():
    FakeClient.instances.clear()
    started = mqtt_runtime.start_mqtt_batch_session(request_payload(), FAKE_MQTT)
    session_id = started["sessionId"]
    client = FakeClient.instances[0]
    pending = []

    def reply_in_reverse(client, topic, message):
        pending.append(message)
        if len(pending) == 2:
            for current in reversed(pending):
                successful_reply(client, topic, current)

    client.publish_hook = reply_in_reverse
    request = request_payload(mqttSessionId=session_id)
    messages = [
        protocol.cmd_request("getConfig", request["uuid"], "doorInfo"),
        protocol.cmd_request("getPermission", request["uuid"], {"page": 0, "size": 5}),
    ]
    result = mqtt_runtime.run_mqtt_concurrent_queries(request, messages, FAKE_MQTT)

    assert result["ok"] is True
    assert result["summary"] == {"requested": 2, "received": 2, "missing": 0, "duplicate": 0, "unrelated": 0, "crossed": 0}
    assert [item["cmd"] for item in result["results"]] == ["getConfig", "getPermission"]
    assert all(item["ok"] for item in result["results"])
    assert all(item["sent"]["payload"]["serialNo"] == item["serialNo"] for item in result["results"])
    assert all(item["reply"] and not item["failureReason"] for item in result["results"])
    mqtt_runtime.stop_mqtt_batch_session({"sessionId": session_id})


def test_concurrent_queries_ignore_other_devices_and_do_not_recount_messages():
    FakeClient.instances.clear()
    started = mqtt_runtime.start_mqtt_batch_session(request_payload(), FAKE_MQTT)
    session_id = started["sessionId"]
    client = FakeClient.instances[0]
    published = []

    def emit_noise_only(client, _topic, message):
        published.append(message)
        if len(published) == 2:
            client.emit(protocol.CMD_REPLY_TOPIC, {"serialNo": "other-request", "uuid": "114C27", "cmd": "getConfig", "code": "000000"})
            client.emit(protocol.CMD_REPLY_TOPIC, {"serialNo": "other-device", "uuid": "OTHER", "cmd": "getConfig", "code": "000000"})

    client.publish_hook = emit_noise_only
    request = request_payload(mqttSessionId=session_id, timeout=0.12)
    messages = [
        protocol.cmd_request("getConfig", request["uuid"], "doorInfo"),
        protocol.cmd_request("getPermission", request["uuid"], {"page": 0, "size": 5}),
    ]

    result = mqtt_runtime.run_mqtt_concurrent_queries(request, messages, FAKE_MQTT)

    assert result["summary"] == {"requested": 2, "received": 0, "missing": 2, "duplicate": 0, "unrelated": 0, "crossed": 0}
    assert len(result["ignoredReplies"]) == 1
    assert len(result["failureReasons"]) == 2
    assert all(item["sent"] and item["expectedReply"] and item["failureReason"] for item in result["results"])
    mqtt_runtime.stop_mqtt_batch_session({"sessionId": session_id})
