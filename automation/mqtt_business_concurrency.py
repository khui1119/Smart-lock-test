from __future__ import annotations

import json
import math
import secrets
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

import mqtt_protocol as protocol

from automation.mqtt_log_format import compact_value, mqtt_log


BUSINESS_SEQUENCE = (
    ("全配置", "getConfig", None),
    ("设备信息", "getConfig", "sysInfo"),
    ("白名单新增", "insertPermission", None),
    ("白名单删除", "delPermission", None),
    ("白名单查询", "getPermission", None),
    ("开锁", "control", {"command": 1}),
    ("设备信息", "getConfig", "sysInfo"),
    ("落锁", "control", {"command": 2}),
)


def parse_stages(value: Any, maximum: int = 100) -> list[int]:
    raw = value if isinstance(value, list) else str(value or "1,2,5,10,20").replace("→", ",").split(",")
    try:
        stages = [int(str(item).strip()) for item in raw if str(item).strip()]
    except ValueError as exc:
        raise protocol.ProtocolError("并发阶梯必须是正整数，例如 1,2,5,10,20") from exc
    if not stages or any(item < 1 or item > maximum for item in stages):
        raise protocol.ProtocolError(f"并发阶梯每档必须在 1~{maximum} 之间")
    return list(dict.fromkeys(stages))


def percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    return round(sorted(values)[max(0, math.ceil(len(values) * ratio) - 1)], 3)


def matching_pending_serial(pending: dict[str, Any], reply_serial: Any) -> str | None:
    return next((serial for serial in pending if protocol.serial_matches(serial, reply_serial)), None)


def matching_owned_serial(serial_owners: dict[str, str], reply_serial: Any) -> tuple[str | None, str | None]:
    """Resolve a reply owner while accepting a lock-truncated serialNo."""
    serial = next((value for value in serial_owners if protocol.serial_matches(value, reply_serial)), None)
    return (serial, serial_owners.get(serial)) if serial else (None, None)


def summarize_error_codes(requests: list[dict[str, Any]]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Aggregate device errors without losing the originating operation."""
    failed = [item for item in requests if item.get("code") not in {None, protocol.SUCCESS_CODE}]
    code_counts = Counter(str(item["code"]) for item in failed)
    detail_counts = Counter(
        (
            str(item.get("name") or item.get("cmd") or "未知指令"),
            str(item.get("cmd") or "-"),
            str(item["code"]),
        )
        for item in failed
    )
    details = [
        {"name": name, "cmd": command, "code": code, "count": count}
        for (name, command, code), count in detail_counts.items()
    ]
    return dict(code_counts), details


def operation_for(sequence: int, client_index: int) -> dict[str, Any]:
    name, command, data = BUSINESS_SEQUENCE[sequence % len(BUSINESS_SEQUENCE)]
    code = f"8{client_index:02d}{(sequence // len(BUSINESS_SEQUENCE)) % 1000:03d}"
    if command == "insertPermission":
        data = {"type": 0, "code": code, "repeat": 0}
    elif command == "delPermission":
        data = {"type": 0, "code": code}
    elif command == "getPermission":
        data = {"page": 0, "size": 5, "code": code}
    return {"name": name, "cmd": command, "data": data}


def summarize_stage(stage: int, started: float, finished: float, requests: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(requests)
    successes = [item for item in requests if item.get("status") == "success"]
    timeouts = sum(item.get("status") == "timeout" for item in requests)
    rtts = [float(item["rttMs"]) for item in successes if item.get("rttMs") is not None]
    duration = max(0.001, finished - started)
    error_codes, error_code_details = summarize_error_codes(requests)
    return {
        "concurrency": stage, "durationSeconds": round(duration, 3), "roundsCompleted": len({item.get("round") for item in requests if item.get("round") is not None}), "totalRequests": total,
        "succeeded": len(successes), "timedOut": timeouts,
        "tps": round(len(successes) / duration, 3),
        "averageRttMs": round(sum(rtts) / len(rtts), 3) if rtts else None,
        "p95RttMs": percentile(rtts, .95), "maxRttMs": round(max(rtts), 3) if rtts else None,
        "lossPercent": round(timeouts * 100 / total, 3) if total else 100.0,
        "errorCodes": error_codes,
        "errorCodeDetails": error_code_details,
        "crossedReplies": sum(bool(item.get("crossed")) for item in requests),
        "duplicateReplies": sum(int(item.get("duplicates") or 0) for item in requests),
        "abnormalReplies": sum(item.get("status") == "abnormal" for item in requests),
    }


@dataclass
class MqttBusinessConcurrencyRunner:
    config: dict[str, Any]
    emit: Callable[[str], None]
    stop_event: threading.Event
    mqtt_module: Any | None = None
    requests: list[dict[str, Any]] = field(default_factory=list)
    client_summaries: dict[str, dict[str, int]] = field(default_factory=dict)
    serial_owners: dict[str, str] = field(default_factory=dict)
    serial_lock: threading.Lock = field(default_factory=threading.Lock)

    def run(self) -> dict[str, Any]:
        mqtt = self.mqtt_module
        if mqtt is None:
            import paho.mqtt.client as mqtt
        stage_results: list[dict[str, Any]] = []
        overall_started = time.monotonic()
        for stage in self.config["stages"]:
            if self.stop_event.is_set():
                break
            stage_requests: list[dict[str, Any]] = []
            self.emit(mqtt_log("档位", 并发=stage, 计划轮数=self.config["stageRounds"], 状态="开始"))
            start_gate = threading.Event()
            ready_events = [threading.Event() for _ in range(stage)]
            stage_clock = {"started": 0.0}
            send_barrier = threading.Barrier(stage)
            complete_barrier = threading.Barrier(stage)
            workers = [threading.Thread(target=self._client_worker, args=(mqtt, stage, index + 1, ready_events[index], start_gate, send_barrier, complete_barrier, stage_clock, stage_requests), daemon=True) for index in range(stage)]
            for worker in workers: worker.start()
            connection_deadline = time.monotonic() + min(10, self.config["timeoutMs"] / 1000 + 2)
            while not all(event.is_set() for event in ready_events) and time.monotonic() < connection_deadline and not self.stop_event.wait(.02):
                pass
            ready_count = sum(event.is_set() for event in ready_events)
            stage_started = time.monotonic()
            stage_clock["started"] = stage_started
            self.emit(mqtt_log("档位", 并发=stage, 已就绪=f"{ready_count}/{stage}", 状态="同步放行"))
            start_gate.set()
            stage_join_deadline = time.monotonic() + self.config["stageRounds"] * ((self.config["timeoutMs"] + self.config["intervalMs"]) / 1000 + 1) + 15
            for worker in workers:
                worker.join(timeout=max(0, stage_join_deadline - time.monotonic()))
            result = summarize_stage(stage, stage_started, time.monotonic(), stage_requests)
            stage_results.append(result)
            self.emit(mqtt_log(
                "档位完成", 并发=stage, 请求=result["totalRequests"], 成功=result["succeeded"],
                超时=result["timedOut"], TPS=result["tps"],
            ))
        total = len(self.requests)
        successes = [item for item in self.requests if item.get("status") == "success"]
        timeouts = sum(item.get("status") == "timeout" for item in self.requests)
        rtts = [float(item["rttMs"]) for item in successes if item.get("rttMs") is not None]
        elapsed = max(.001, time.monotonic() - overall_started)
        error_codes, error_code_details = summarize_error_codes(self.requests)
        return {
            "totalRequests": total, "succeeded": len(successes), "timedOut": timeouts,
            "tps": round(len(successes) / elapsed, 3),
            "averageRttMs": round(sum(rtts) / len(rtts), 3) if rtts else None,
            "p95RttMs": percentile(rtts, .95), "maxRttMs": round(max(rtts), 3) if rtts else None,
            "lossPercent": round(timeouts * 100 / total, 3) if total else 100.0,
            "errorCodes": error_codes,
            "errorCodeDetails": error_code_details,
            "crossedReplies": sum(bool(item.get("crossed")) for item in self.requests),
            "duplicateReplies": sum(int(item.get("duplicates") or 0) for item in self.requests),
            "abnormalReplies": sum(item.get("status") == "abnormal" for item in self.requests),
            "stages": stage_results, "clients": [{"clientId": key, **value} for key, value in self.client_summaries.items()],
            "requests": [{key: value for key, value in item.items() if key != "sentAtMono"} for item in self.requests],
        }

    def _client_worker(self, mqtt: Any, stage: int, client_index: int, ready_event: threading.Event, start_gate: threading.Event, send_barrier: threading.Barrier, complete_barrier: threading.Barrier, stage_clock: dict[str, float], stage_requests: list[dict[str, Any]]) -> None:
        client_id = f"load-{secrets.token_hex(5)}"
        client_label = f"客户端{client_index:02d}"
        stats = self.client_summaries.setdefault(client_id, {"sent": 0, "received": 0, "timedOut": 0})
        pending: dict[str, dict[str, Any]] = {}
        completed: set[str] = set()
        condition = threading.Condition()
        connected = threading.Event()
        subscribed = threading.Event()
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        if self.config.get("username"): client.username_pw_set(self.config["username"], self.config.get("password") or None)
        def on_connect(c, _u, _f, reason, _p=None):
            if int(getattr(reason, "value", reason)) == 0:
                connected.set()
                c.subscribe(protocol.CMD_REPLY_TOPIC, qos=1)
        def on_subscribe(_c, _u, _mid, reason_codes, _p=None):
            if not reason_codes or all(int(getattr(code, "value", code)) < 128 for code in reason_codes):
                subscribed.set()
        def on_message(_c, _u, message):
            try: payload = json.loads(message.payload.decode("utf-8"))
            except Exception:
                self.emit(mqtt_log("异常回复", 并发=stage, 客户端=client_label, 原因="非JSON")); return
            serial = str(payload.get("serialNo") or "") if isinstance(payload, dict) else ""
            with condition:
                completed_serial = next((value for value in completed if protocol.serial_matches(value, serial)), None)
                if completed_serial:
                    for item in reversed(self.requests):
                        if item.get("serialNo") == completed_serial:
                            if item.get("status") == "timeout":
                                item["lateReplyTopic"] = message.topic
                                item["lateReplyPayload"] = payload
                                self.emit(mqtt_log("迟到", 并发=stage, 轮次=item.get("round"), 客户端=client_label, 指令=item.get("name"), serialNo=serial, code=payload.get("code")))
                            else:
                                item["duplicates"] = int(item.get("duplicates") or 0) + 1
                                self.emit(mqtt_log("重复", 并发=stage, 轮次=item.get("round"), 客户端=client_label, 指令=item.get("name"), serialNo=serial, code=payload.get("code")))
                            break
                    return
                request_serial = matching_pending_serial(pending, serial)
                item = pending.get(request_serial) if request_serial else None
                if item is None:
                    with self.serial_lock:
                        owned_serial, owner_client = matching_owned_serial(self.serial_owners, serial)
                    if owned_serial and owner_client != client_id:
                        return
                    if str(payload.get("uuid") or "") == self.config["uuid"]:
                        self.emit(mqtt_log("未知回复", 并发=stage, 客户端=client_label, cmd=payload.get("cmd"), serialNo=serial or "-", code=payload.get("code"), data=compact_value(payload.get("data"))))
                    return
                if request_serial is None:
                    return
                if str(payload.get("uuid") or "") != self.config["uuid"] or payload.get("cmd") != item["cmd"]:
                    item["crossed"] = True
                    self.emit(mqtt_log("串包", 并发=stage, 轮次=item.get("round"), 客户端=client_label, 预期cmd=item["cmd"], 实际cmd=payload.get("cmd"), serialNo=serial))
                    return
                item["code"] = payload.get("code")
                item["rttMs"] = round((time.monotonic() - item["sentAtMono"]) * 1000, 3)
                item["status"] = "success" if payload.get("code") == protocol.SUCCESS_CODE else "abnormal"
                item["replyTopic"] = message.topic
                item["replyPayload"] = payload
                pending.pop(request_serial, None); completed.add(request_serial); condition.notify_all()
                stats["received"] += 1
                self.emit(mqtt_log(
                    "接收", 并发=stage, 轮次=item.get("round"), 客户端=client_label,
                    指令=item["name"], serialNo=serial, code=payload.get("code"),
                    RTT=f"{item['rttMs']}ms", data=compact_value(payload.get("data")),
                ))
        client.on_connect, client.on_subscribe, client.on_message = on_connect, on_subscribe, on_message
        try:
            client.connect(self.config["host"], self.config["port"], keepalive=self.config["keepalive"]); client.loop_start()
            setup_timeout = min(10, self.config["timeoutMs"] / 1000 + 2)
            if not connected.wait(setup_timeout):
                self.emit(mqtt_log("连接失败", 并发=stage, 客户端=client_label, 原因="连接Broker超时")); return
            if not subscribed.wait(setup_timeout):
                self.emit(mqtt_log("连接失败", 并发=stage, 客户端=client_label, 原因="应答主题订阅超时")); return
            ready_event.set()
            if not start_gate.wait(min(12, self.config["timeoutMs"] / 1000 + 4)):
                self.emit(mqtt_log("连接失败", 并发=stage, 客户端=client_label, 原因="等待统一起跑超时")); return
            sequence = 0
            for _ in range(self.config["stageRounds"]):
                if self.stop_event.is_set(): break
                try:
                    send_barrier.wait(timeout=self.config["timeoutMs"] / 1000 + 5)
                except threading.BrokenBarrierError:
                    break
                if self.stop_event.is_set(): break
                operation = operation_for(sequence, client_index); sequence += 1
                message = protocol.cmd_request(operation["cmd"], self.config["uuid"], operation["data"])
                serial = str(message.payload["serialNo"])
                round_number = sequence
                item = {**operation, "clientId": client_id, "stage": stage, "round": round_number, "serialNo": serial,
                        "sentTopic": message.topic, "sentPayload": message.payload, "replyTopic": None, "replyPayload": None,
                        "sentAtMono": time.monotonic(), "sentAtUtcUs": time.time_ns() // 1000,
                        "status": "pending", "duplicates": 0}
                with condition: pending[serial] = item
                with self.serial_lock: self.serial_owners[serial] = client_id
                self.requests.append(item); stage_requests.append(item); stats["sent"] += 1
                client.publish(message.topic, json.dumps(message.payload, ensure_ascii=False, separators=(",", ":")), qos=1)
                self.emit(mqtt_log(
                    "发送", 并发=stage, 轮次=round_number, 客户端=client_label,
                    指令=operation["name"], cmd=operation["cmd"], serialNo=serial,
                    data=compact_value(operation.get("data")),
                ))
                with condition:
                    condition.wait_for(lambda: serial not in pending or self.stop_event.is_set(), timeout=self.config["timeoutMs"] / 1000)
                    if serial in pending:
                        item["status"] = "timeout"; pending.pop(serial, None); completed.add(serial); stats["timedOut"] += 1
                        self.emit(mqtt_log("超时", 并发=stage, 轮次=round_number, 客户端=client_label, 指令=item["name"], serialNo=serial, 等待=f"{self.config['timeoutMs']}ms"))
                try:
                    complete_barrier.wait(timeout=self.config["timeoutMs"] / 1000 + 5)
                except threading.BrokenBarrierError:
                    break
                if self.stop_event.wait(self.config["intervalMs"] / 1000): break
            end = time.monotonic() + self.config["timeoutMs"] / 1000
            while pending and time.monotonic() < end and not self.stop_event.is_set():
                with condition: condition.wait(.05)
            with condition:
                for serial, entry in list(pending.items()): entry["status"] = "timeout"; completed.add(serial); stats["timedOut"] += 1
                pending.clear()
        except Exception as exc:
            self.emit(mqtt_log("客户端失败", 并发=stage, 客户端=client_label, 原因=str(exc)))
        finally:
            try: client.disconnect(); client.loop_stop()
            except Exception: pass
