from __future__ import annotations

import hashlib
import json
import queue
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

import mqtt_protocol as protocol
import ble_protocol
from automation import ble_runtime


PHYSICAL_SESSIONS: dict[str, "MqttPasswordDoorSession"] = {}
PHYSICAL_SESSIONS_LOCK = threading.Lock()
SHARED_PHYSICAL_MQTT_HUBS: dict[str, "SharedPhysicalMqttHub"] = {}
SHARED_PHYSICAL_MQTT_HUBS_LOCK = threading.Lock()
TERMINAL_STATUSES = {"passed", "failed", "cancelled"}
DOOR_STATE_ALARM_TYPE = 0
LOCK_STATE_ALARM_TYPE = 1
OPEN_TIMEOUT_ALARM_TYPE = 3
STATE_CLOSED = "0"
STATE_OPEN = "1"
SCENARIO_PASSWORD_DOOR = "mqttPasswordDoor"
SCENARIO_OPEN_TIMEOUT = "mqttOpenTimeout"
SCENARIO_PASSWORD_SILENT = "mqttPasswordSilent"
SCENARIO_PASSWORD_REJECTED = "mqttPasswordRejected"
SCENARIO_REMOTE_DOOR = "mqttRemoteDoor"
SCENARIO_AUTO_LOCK = "mqttAutoLock"
SCENARIO_BLE_ONE_KEY_UNLOCK = "mqttBleOneKeyUnlock"
SCENARIO_BLE_REMOTE_DOOR = "bleRemoteDoor"
AUTO_LOCK_MQTT_DELIVERY_GRACE_SECONDS = 1.0
PHYSICAL_CYCLE_SETTLE_SECONDS = 1.5
AUTO_LOCK_AFTER_CLOSE_OBSERVATION_SECONDS = 1.5
SUPPORTED_SCENARIOS = {
    SCENARIO_PASSWORD_DOOR,
    SCENARIO_OPEN_TIMEOUT,
    SCENARIO_PASSWORD_SILENT,
    SCENARIO_PASSWORD_REJECTED,
    SCENARIO_REMOTE_DOOR,
    SCENARIO_AUTO_LOCK,
    SCENARIO_BLE_ONE_KEY_UNLOCK,
    SCENARIO_BLE_REMOTE_DOOR,
}


class PhysicalScenarioError(RuntimeError):
    def __init__(self, code: str, message: str, phase: str, *, peak_load: float = 0.0) -> None:
        super().__init__(message)
        self.code = code
        self.phase = phase
        self.peak_load = peak_load


def validate_open_timeout_timing(
    unlock_event: dict[str, Any],
    timeout_event: dict[str, Any],
    configured_seconds: float,
) -> float:
    """Return elapsed seconds from unlock report to timeout report, enforcing ±1 second."""
    try:
        unlock_received_at = float(unlock_event["receivedAt"])
        timeout_received_at = float(timeout_event["receivedAt"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PhysicalScenarioError(
            "OPEN_TIMEOUT_TIMESTAMP_MISSING",
            f"开锁或开门超时上报缺少有效接收时间，无法校验 {configured_seconds:g} 秒时序",
            "open_timeout_report",
        ) from exc
    elapsed = max(0.0, timeout_received_at - unlock_received_at)
    earliest = max(0.0, float(configured_seconds) - 1.0)
    latest = float(configured_seconds) + 1.0
    if elapsed < earliest:
        raise PhysicalScenarioError(
            "OPEN_TIMEOUT_REPORTED_TOO_EARLY",
            f"开门超时上报过早：应在开锁后 {configured_seconds:g}±1 秒上报，实际约 {elapsed:.2f} 秒",
            "open_timeout_report",
        )
    if elapsed > latest:
        raise PhysicalScenarioError(
            "OPEN_TIMEOUT_REPORTED_TOO_LATE",
            f"开门超时上报过晚：应在开锁后 {configured_seconds:g}±1 秒上报，实际约 {elapsed:.2f} 秒",
            "open_timeout_report",
        )
    return elapsed


def validate_auto_lock_timing(
    reference_event: dict[str, Any],
    lock_event: dict[str, Any],
    expected_seconds: float,
    *,
    tolerance_seconds: float,
    reference_label: str,
    expectation_label: str = "",
) -> float:
    """Validate an automatic lock report against the relevant physical event."""
    reference_payload = reference_event.get("payload") if isinstance(reference_event, dict) else None
    lock_payload = lock_event.get("payload") if isinstance(lock_event, dict) else None
    try:
        reference_reported_at = float(reference_payload["time"]) if isinstance(reference_payload, dict) else None
        lock_reported_at = float(lock_payload["time"]) if isinstance(lock_payload, dict) else None
    except (KeyError, TypeError, ValueError):
        reference_reported_at = None
        lock_reported_at = None
    try:
        reference_received_at = float(reference_event["receivedAt"])
        lock_received_at = float(lock_event["receivedAt"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PhysicalScenarioError(
            "AUTO_LOCK_TIMESTAMP_MISSING",
            f"{reference_label}或自动关锁上报缺少有效接收时间，无法校验自动关锁时序",
            "auto_lock_report",
        ) from exc
    elapsed = (
        lock_reported_at - reference_reported_at
        if reference_reported_at is not None and lock_reported_at is not None
        else lock_received_at - reference_received_at
    )
    earliest = max(0.0, float(expected_seconds) - float(tolerance_seconds))
    latest = float(expected_seconds) + float(tolerance_seconds)
    expectation = expectation_label or f"{expected_seconds:g}±{tolerance_seconds:g} 秒"
    if elapsed < earliest:
        raise PhysicalScenarioError(
            "AUTO_LOCK_REPORTED_TOO_EARLY",
            f"自动关锁上报过早：应在{reference_label}后 {expectation}上报，实际约 {elapsed:.2f} 秒",
            "auto_lock_report",
        )
    if elapsed > latest:
        raise PhysicalScenarioError(
            "AUTO_LOCK_REPORTED_TOO_LATE",
            f"自动关锁上报过晚：应在{reference_label}后 {expectation}上报，实际约 {elapsed:.2f} 秒",
            "auto_lock_report",
        )
    return elapsed


@dataclass
class RobotActionResult:
    name: str
    elapsed_ms: int
    peak_load: float
    final_state: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "elapsedMs": self.elapsed_ms,
            "peakLoad": self.peak_load,
            "message": self.final_state.get("message", ""),
            "error": self.final_state.get("error", ""),
        }


class RobotHttpClient:
    def __init__(self, config: dict[str, Any]) -> None:
        raw_base_url = str(config.get("baseUrl") or "http://127.0.0.1:8877").rstrip("/")
        parsed = urlparse(raw_base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise PhysicalScenarioError(
                "ROBOT_URL_INVALID",
                "机械臂地址必须是本机 HTTP 地址，例如 http://127.0.0.1:8877",
                "preflight",
            )
        self.base_url = raw_base_url
        self.request_timeout = max(1.0, min(30.0, float(config.get("requestTimeout") or 5)))
        self.step_timeout = max(5.0, min(180.0, float(config.get("stepTimeout") or 45)))
        self.workflow_timeout = max(10.0, min(600.0, float(config.get("workflowTimeout") or 180)))
        self.poll_interval = max(0.05, min(1.0, float(config.get("pollInterval") or 0.15)))

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        try:
            with urlopen(request, timeout=self.request_timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("detail")
            except Exception:
                detail = None
            raise PhysicalScenarioError(
                "ROBOT_HTTP_ERROR",
                str(detail or f"机械臂接口返回 HTTP {exc.code}"),
                "robot",
            ) from exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise PhysicalScenarioError(
                "ROBOT_UNREACHABLE",
                f"无法访问机械臂服务 {self.base_url}：{exc}",
                "preflight",
            ) from exc
        if not isinstance(payload, dict):
            raise PhysicalScenarioError("ROBOT_RESPONSE_INVALID", "机械臂接口返回格式不是对象", "robot")
        return payload

    def state(self) -> dict[str, Any]:
        return self._request("GET", "/api/state")

    def preflight(self, required_keys: list[str], workflow_names: list[str]) -> dict[str, Any]:
        state = self.state()
        if not state.get("connected"):
            raise PhysicalScenarioError("ROBOT_NOT_CONNECTED", "机械臂尚未连接", "preflight")
        if not state.get("synced") or not state.get("coordinate"):
            raise PhysicalScenarioError("ROBOT_NOT_SYNCED", "机械臂尚未读取并同步坐标", "preflight")
        if state.get("moving") or (state.get("workflow") or {}).get("running"):
            raise PhysicalScenarioError("ROBOT_BUSY", "机械臂正在移动或执行其他流程", "preflight")
        available_keys = {str(item.get("name")) for item in state.get("keypad_points") or []}
        missing_keys = [key for key in required_keys if key not in available_keys]
        if missing_keys:
            raise PhysicalScenarioError(
                "ROBOT_KEYPAD_NOT_CALIBRATED",
                f"机械臂键盘标定缺少按键：{', '.join(missing_keys)}",
                "preflight",
            )
        available_workflows = {str(item.get("name")) for item in state.get("workflows") or []}
        missing_workflows = [name for name in workflow_names if name not in available_workflows]
        if missing_workflows:
            raise PhysicalScenarioError(
                "ROBOT_WORKFLOW_MISSING",
                f"机械臂缺少流程：{', '.join(missing_workflows)}",
                "preflight",
            )
        return state

    def _peak_load(self, state: dict[str, Any]) -> float:
        loads = state.get("loads") or []
        return max((abs(float(value)) for value in loads), default=0.0)

    def _wait_workflow(
        self,
        name: str,
        timeout: float,
        cancel_event: threading.Event,
    ) -> RobotActionResult:
        started = time.time()
        peak_load = 0.0
        last_state: dict[str, Any] = {}
        while time.time() - started < timeout:
            if cancel_event.is_set():
                self.stop_workflow()
                raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
            last_state = self.state()
            peak_load = max(peak_load, self._peak_load(last_state))
            workflow = last_state.get("workflow") or {}
            if not workflow.get("running"):
                error = str(last_state.get("error") or "").strip()
                if error:
                    code = "ROBOT_LOAD_EXCEEDED" if "负载" in error else "ROBOT_ACTION_FAILED"
                    raise PhysicalScenarioError(code, error, name, peak_load=peak_load)
                return RobotActionResult(
                    name=name,
                    elapsed_ms=int((time.time() - started) * 1000),
                    peak_load=peak_load,
                    final_state=last_state,
                )
            cancel_event.wait(self.poll_interval)
        self.stop_workflow()
        raise PhysicalScenarioError("ROBOT_ACTION_TIMEOUT", f"机械臂动作超时：{name}", name)

    def run_key_sequence(self, keys: list[str], cancel_event: threading.Event) -> RobotActionResult:
        started = time.time()
        peak_load = 0.0
        final_state: dict[str, Any] = {}
        for index, key in enumerate(keys, start=1):
            if cancel_event.is_set():
                raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
            self._request(
                "POST",
                "/api/workflows/test-step",
                {
                    "point_name": f"按键 {key}",
                    "target_type": "keypad",
                    "wait_ms": 0,
                    "action": "press",
                    "press_depth_mm": None,
                    "key_name": key,
                },
            )
            result = self._wait_workflow(f"按键 {index}/{len(keys)}", self.step_timeout, cancel_event)
            peak_load = max(peak_load, result.peak_load)
            final_state = result.final_state
        return RobotActionResult(
            name="动态密码输入",
            elapsed_ms=int((time.time() - started) * 1000),
            peak_load=peak_load,
            final_state=final_state,
        )

    def run_saved_workflow(
        self,
        workflow_name: str,
        cancel_event: threading.Event,
    ) -> RobotActionResult:
        self._request("POST", f"/api/workflows/{quote(workflow_name, safe='')}/run", {})
        return self._wait_workflow(workflow_name, self.workflow_timeout, cancel_event)

    def stop_workflow(self) -> None:
        try:
            state = self.state()
            if (state.get("workflow") or {}).get("running"):
                self._request("POST", "/api/workflows/stop", {})
        except Exception:
            pass


class SharedPhysicalMqttHub:
    """Keep one broker subscription alive and fan messages out to active physical cases."""

    def __init__(
        self,
        broker: dict[str, Any],
        *,
        mqtt_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.listener_id = uuid.uuid4().hex[:16]
        self.broker = dict(broker or {})
        self.mqtt_factory = mqtt_factory or import_paho_client
        self.client: Any | None = None
        self.ready = threading.Event()
        self.lock = threading.RLock()
        self.listeners: dict[str, Callable[[dict[str, Any]], None]] = {}
        self.started = False
        self.closed = False
        self.subscription_acks = 0
        self.last_error = ""
        self.created_at = time.time()

    def start(self) -> None:
        with self.lock:
            if self.started and not self.closed:
                return
            host = str(self.broker.get("host") or "").strip()
            if not host:
                raise PhysicalScenarioError("MQTT_HOST_MISSING", "请填写 MQTT Host", "mqtt_subscribe")
            self.client = self.mqtt_factory()
            username = self.broker.get("username") or None
            if username:
                self.client.username_pw_set(username, self.broker.get("password") or None)
            self.client.on_connect = self._on_connect
            self.client.on_disconnect = self._on_disconnect
            self.client.on_subscribe = self._on_subscribe
            self.client.on_message = self._on_message
            self.closed = False
            self.started = True
            try:
                self.client.connect(
                    host,
                    int(self.broker.get("port") or 1883),
                    keepalive=int(self.broker.get("keepalive") or 30),
                )
                self.client.loop_start()
            except Exception:
                self.started = False
                self.client = None
                raise

    def wait_ready(self, cancel_event: threading.Event | None = None, timeout: float = 10.0) -> None:
        self.start()
        deadline = time.time() + max(1.0, float(timeout))
        while time.time() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
            if self.ready.wait(timeout=min(0.1, max(0.0, deadline - time.time()))):
                return
        detail = f"：{self.last_error}" if self.last_error else ""
        raise PhysicalScenarioError(
            "MQTT_SUBSCRIBE_TIMEOUT",
            f"批次级 MQTT 上报监听未就绪{detail}",
            "mqtt_subscribe",
        )

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> str:
        token = uuid.uuid4().hex[:16]
        with self.lock:
            self.listeners[token] = callback
        return token

    def remove_listener(self, token: str) -> None:
        with self.lock:
            self.listeners.pop(token, None)

    def publish(self, topic: str, payload: str, qos: int = 0) -> Any:
        with self.lock:
            client = self.client
        if client is None or not self.ready.is_set():
            raise PhysicalScenarioError("MQTT_LISTENER_NOT_READY", "批次级 MQTT 监听连接当前不可用", "mqtt_publish")
        return client.publish(topic, payload, qos=qos)

    def status(self) -> dict[str, Any]:
        with self.lock:
            listener_count = len(self.listeners)
        return {
            "ok": self.ready.is_set(),
            "listenerId": self.listener_id,
            "status": "ready" if self.ready.is_set() else "connecting",
            "subscriptions": [protocol.EVENT_TOPIC, protocol.CMD_REPLY_TOPIC],
            "activeCases": listener_count,
            "error": self.last_error,
        }

    def close(self) -> None:
        with self.lock:
            client = self.client
            self.client = None
            self.started = False
            self.closed = True
            self.ready.clear()
            self.listeners.clear()
        if client is not None:
            try:
                client.loop_stop()
                client.disconnect()
            except Exception:
                pass

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        self.ready.clear()
        self.subscription_acks = 0
        if getattr(reason_code, "is_failure", False):
            self.last_error = f"MQTT 连接失败：{reason_code}"
            return
        self.last_error = ""
        client.subscribe(protocol.EVENT_TOPIC, qos=0)
        client.subscribe(protocol.CMD_REPLY_TOPIC, qos=0)

    def _on_disconnect(self, client, userdata, disconnect_flags=None, reason_code=None, properties=None) -> None:
        self.ready.clear()
        if not self.closed:
            self.last_error = f"MQTT 连接已断开：{reason_code}"

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties=None) -> None:
        failed = any(getattr(code, "is_failure", False) for code in (reason_codes or []))
        if failed:
            self.last_error = f"MQTT 订阅失败 mid={mid}"
            return
        self.subscription_acks += 1
        if self.subscription_acks >= 2:
            self.last_error = ""
            self.ready.set()

    def _on_message(self, client, userdata, mqtt_message) -> None:
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        item = {
            "topic": mqtt_message.topic,
            "payload": payload,
            "raw": raw,
            "receivedAt": time.time(),
            "retain": bool(getattr(mqtt_message, "retain", False)),
        }
        with self.lock:
            listeners = list(self.listeners.values())
        for callback in listeners:
            try:
                callback(dict(item))
            except Exception:
                continue


def _shared_physical_mqtt_hub_key(broker: dict[str, Any]) -> str:
    identity = {
        "host": str(broker.get("host") or "").strip().lower(),
        "port": int(broker.get("port") or 1883),
        "username": str(broker.get("username") or ""),
        "password": str(broker.get("password") or ""),
        "keepalive": int(broker.get("keepalive") or 30),
    }
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()


def get_shared_physical_mqtt_hub(broker: dict[str, Any]) -> SharedPhysicalMqttHub:
    key = _shared_physical_mqtt_hub_key(broker)
    with SHARED_PHYSICAL_MQTT_HUBS_LOCK:
        hub = SHARED_PHYSICAL_MQTT_HUBS.get(key)
        if hub is None:
            hub = SharedPhysicalMqttHub(broker)
            SHARED_PHYSICAL_MQTT_HUBS[key] = hub
    return hub


def start_shared_physical_mqtt_listener(request: dict[str, Any]) -> dict[str, Any]:
    broker = request.get("broker") or {}
    hub = get_shared_physical_mqtt_hub(broker)
    hub.wait_ready(timeout=float(request.get("timeout") or 10))
    return hub.status()


class MqttPasswordDoorSession:
    def __init__(
        self,
        request: dict[str, Any],
        *,
        mqtt_factory: Callable[[], Any] | None = None,
        mqtt_hub: SharedPhysicalMqttHub | None = None,
        robot: Any | None = None,
        ble_factory: Callable[[dict[str, Any]], Any] | None = None,
        auto_start: bool = True,
    ) -> None:
        self.run_id = uuid.uuid4().hex[:16]
        self.request = request
        self.scenario = str(request.get("scenario") or SCENARIO_PASSWORD_DOOR).strip()
        self.device_uuid = str(request.get("uuid") or "").strip()
        self.password = str(request.get("password") or "").strip()
        self.physical_digit = str(request.get("physicalDigit") or "").strip()
        self.ble_config = dict(request.get("ble") or {})
        default_event_transport = (
            "ble" if self.scenario in {SCENARIO_BLE_ONE_KEY_UNLOCK, SCENARIO_BLE_REMOTE_DOOR} else "mqtt"
        )
        self.event_transport = str(request.get("eventTransport") or default_event_transport).strip().lower()
        self.uses_ble_events = self.event_transport == "ble"
        self.active_ble_session: Any | None = None
        self.rejection_reason = str(request.get("rejectionReason") or "").strip()
        self.open_workflow = str((request.get("robot") or {}).get("openWorkflow") or "开门轨迹").strip()
        self.close_workflow = str((request.get("robot") or {}).get("closeWorkflow") or "关门轨迹").strip()
        self.event_timeout = max(1.0, min(180.0, float(request.get("eventTimeout") or 30)))
        self.silence_timeout = max(1.0, min(30.0, float(request.get("silenceTimeout") or 5)))
        self.silence_policy = str(request.get("silencePolicy") or "success").strip()
        self.open_timeout_seconds = max(1.0, min(180.0, float(request.get("openTimeoutSeconds") or 5)))
        try:
            self.auto_lock_enabled = int(request.get("autoLockEnabled") or 0)
        except (TypeError, ValueError) as exc:
            raise PhysicalScenarioError("AUTO_LOCK_VALUE_INVALID", "自动关锁开关仅支持 0 或 1", "preflight") from exc
        self.cancel_event = threading.Event()
        self.subscribed = threading.Event()
        self.subscription_acks = 0
        self.required_subscription_acks = (
            2 if self.scenario in {SCENARIO_REMOTE_DOOR, SCENARIO_BLE_ONE_KEY_UNLOCK, SCENARIO_BLE_REMOTE_DOOR} else 1
        )
        self.messages: queue.Queue[dict[str, Any]] = queue.Queue()
        self.pending_messages: deque[dict[str, Any]] = deque()
        self.events: list[dict[str, Any]] = []
        self.actions: list[dict[str, Any]] = []
        self.safe_recovery_required = False
        self.safety_recovery: dict[str, Any] = {
            "attempted": False,
            "status": "not_required",
            "message": "门未进入机械臂开门阶段，无需恢复",
            "actions": [],
        }
        self.status_name = "pending"
        self.phase = "pending"
        self.message = "等待启动"
        self.error_code = ""
        self.error = ""
        self.failure_peak_load = 0.0
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.use_shared_mqtt_hub = mqtt_hub is not None or mqtt_factory is None
        self.mqtt_hub = mqtt_hub
        self.mqtt_factory = mqtt_factory or import_paho_client
        self.robot = robot or RobotHttpClient(request.get("robot") or {})
        self.ble_factory = ble_factory or create_physical_ble_session
        self.thread = threading.Thread(target=self.run, daemon=True, name=f"mqtt-physical-{self.run_id}")
        self._validate_request()
        if auto_start:
            self.thread.start()

    def _validate_request(self) -> None:
        protocol.require_uuid(self.device_uuid)
        if self.scenario not in SUPPORTED_SCENARIOS:
            raise PhysicalScenarioError("PHYSICAL_SCENARIO_UNSUPPORTED", f"不支持的物理闭环场景：{self.scenario}", "preflight")
        requires_password = self.scenario not in {SCENARIO_REMOTE_DOOR, SCENARIO_BLE_ONE_KEY_UNLOCK, SCENARIO_BLE_REMOTE_DOOR}
        if requires_password and (not self.password or not self.password.isdigit()):
            raise PhysicalScenarioError(
                "PASSWORD_UNSUPPORTED",
                "机械臂密码闭环仅支持数字密码",
                "preflight",
            )
        if requires_password and len(self.password) != 6:
            raise PhysicalScenarioError("PASSWORD_LENGTH_INVALID", "机械臂闭环密码必须是 6 位数字", "preflight")
        if self.silence_policy not in {"all", "success"}:
            raise PhysicalScenarioError("SILENCE_POLICY_INVALID", "无上报判定策略仅支持 all 或 success", "preflight")
        if self.auto_lock_enabled not in {0, 1}:
            raise PhysicalScenarioError("AUTO_LOCK_VALUE_INVALID", "自动关锁开关仅支持 0 或 1", "preflight")
        if self.uses_ble_events:
            borrowed_session = bool(str(self.ble_config.get("sessionId") or "").strip())
            if self.physical_digit not in set("0123456789"):
                if self.scenario == SCENARIO_BLE_ONE_KEY_UNLOCK:
                    raise PhysicalScenarioError("BLE_DIGIT_INVALID", "一键开锁机械臂用例必须指定数字 0~9", "preflight")
            if not borrowed_session and not str(self.ble_config.get("scanSn") or "").strip():
                raise PhysicalScenarioError(
                    "BLE_TARGET_MISSING",
                    "请填写设备 UUID；BLE 物理闭环将按该 UUID 扫描设备",
                    "preflight",
                )
            if not borrowed_session and not str(self.ble_config.get("authKey") or "").strip():
                raise PhysicalScenarioError("BLE_AUTH_KEY_MISSING", "请填写物理闭环 BLE 认证秘钥", "preflight")
        if self.event_transport not in {"mqtt", "ble"}:
            raise PhysicalScenarioError("EVENT_TRANSPORT_INVALID", "物理闭环上报通道仅支持 MQTT 或 BLE", "preflight")
        broker = self.request.get("broker") or {}
        if not self.uses_ble_events and not str(broker.get("host") or "").strip():
            raise PhysicalScenarioError("MQTT_HOST_MISSING", "请填写 MQTT Host", "preflight")
        if not self.open_workflow or not self.close_workflow:
            raise PhysicalScenarioError("ROBOT_WORKFLOW_MISSING", "请配置开门和关门流程名称", "preflight")

    def _set_phase(self, phase: str, message: str) -> None:
        self.phase = phase
        self.message = message

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        self.events.append({"type": "connect", "reason": str(reason_code)})
        if getattr(reason_code, "is_failure", False):
            return
        client.subscribe(protocol.EVENT_TOPIC, qos=0)
        if self.scenario in {SCENARIO_REMOTE_DOOR, SCENARIO_BLE_ONE_KEY_UNLOCK, SCENARIO_BLE_REMOTE_DOOR}:
            client.subscribe(protocol.CMD_REPLY_TOPIC, qos=0)

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties=None) -> None:
        failed = any(getattr(code, "is_failure", False) for code in (reason_codes or []))
        self.events.append({"type": "subscribe", "mid": mid, "failed": failed})
        if failed:
            return
        self.subscription_acks += 1
        if self.subscription_acks >= self.required_subscription_acks:
            self.subscribed.set()

    def _on_message(self, client, userdata, mqtt_message) -> None:
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        item = {
            "topic": mqtt_message.topic,
            "payload": payload,
            "raw": raw,
            "receivedAt": time.time(),
            "retain": bool(getattr(mqtt_message, "retain", False)),
        }
        self._accept_mqtt_item(item)

    def _accept_mqtt_item(self, item: dict[str, Any]) -> None:
        self.events.append(
            {
                "type": "message",
                "topic": item["topic"],
                "payload": item["payload"],
                "receivedAt": item["receivedAt"],
                "retain": bool(item.get("retain")),
            }
        )
        if item.get("retain"):
            return
        self.messages.put(item)

    @staticmethod
    def _integer_field(value: Any) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            try:
                return int(value.strip())
            except ValueError:
                return None
        return None

    def _access_matches(self, item: dict[str, Any]) -> bool:
        payload = item.get("payload")
        if not self._event_topic_matches(item) or not isinstance(payload, dict):
            return False
        data = payload.get("data")
        return (
            self._uuid_matches(payload)
            and payload.get("cmd") == "access"
            and isinstance(data, dict)
            and self._integer_field(data.get("type")) == 0
            and self._integer_field(data.get("result")) == 0
            and str(data.get("code") or "") == self.password
        )

    def _access_failure_matches(self, item: dict[str, Any]) -> bool:
        payload = item.get("payload")
        if not self._event_topic_matches(item) or not isinstance(payload, dict):
            return False
        data = payload.get("data")
        result = self._integer_field(data.get("result")) if isinstance(data, dict) else None
        return (
            self._uuid_matches(payload)
            and payload.get("cmd") == "access"
            and isinstance(data, dict)
            and self._integer_field(data.get("type")) == 0
            and result is not None
            and result != 0
            and str(data.get("code") or "") == self.password
        )

    def _uuid_matches(self, payload: dict[str, Any]) -> bool:
        return str(payload.get("uuid") or "").strip().upper() == self.device_uuid.upper()

    def _alarm_matches(self, item: dict[str, Any], alarm_type: int, value: str) -> bool:
        payload = item.get("payload")
        if not self._event_topic_matches(item) or not isinstance(payload, dict):
            return False
        data = payload.get("data")
        return (
            self._uuid_matches(payload)
            and payload.get("cmd") == "alarm"
            and isinstance(data, dict)
            and self._integer_field(data.get("type")) == alarm_type
            and str(data.get("value", "")) == value
        )

    def _alarm_type_matches(self, item: dict[str, Any], alarm_type: int) -> bool:
        payload = item.get("payload")
        if not self._event_topic_matches(item) or not isinstance(payload, dict):
            return False
        data = payload.get("data")
        return (
            self._uuid_matches(payload)
            and payload.get("cmd") == "alarm"
            and isinstance(data, dict)
            and self._integer_field(data.get("type")) == alarm_type
        )

    def _same_device_event(self, item: dict[str, Any]) -> bool:
        payload = item.get("payload")
        return (
            self._event_topic_matches(item)
            and isinstance(payload, dict)
            and self._uuid_matches(payload)
            and payload.get("cmd") in {"access", "alarm"}
        )

    @staticmethod
    def _event_topic_matches(item: dict[str, Any]) -> bool:
        return item.get("topic") == protocol.EVENT_TOPIC or item.get("transport") == "ble"

    def _event_source_label(self) -> str:
        return "BLE Notify" if self.uses_ble_events else "MQTT"

    def _report_name(self, text: str) -> str:
        return f"{self._event_source_label()} {text}"

    def _normalize_ble_event(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        ble_payload = event.get("payload")
        if not isinstance(ble_payload, dict):
            return []
        command = str(ble_payload.get("command") or "").lower()
        received_at = float(event.get("receivedAt") or time.time())
        source_topic = event.get("topic") or "BLE Notify"
        normalized: list[dict[str, Any]] = []

        def append_event(command_name: str, data: dict[str, Any]) -> None:
            normalized.append(
                {
                    "transport": "ble",
                    "topic": source_topic,
                    "receivedAt": received_at,
                    "payload": {
                        "cmd": command_name,
                        "uuid": self.device_uuid,
                        "data": data,
                    },
                    "blePayload": ble_payload,
                }
            )

        if command == "0x70":
            for item in ble_payload.get("tlv") or []:
                if not isinstance(item, dict):
                    continue
                tag = str(item.get("tag") or "").lower()
                value_hex = str(item.get("valueHex") or "").replace(" ", "").upper()
                if len(value_hex) < 2:
                    continue
                value = value_hex[:2]
                if tag == "0x05" and value in {"00", "01"}:
                    append_event("alarm", {"type": LOCK_STATE_ALARM_TYPE, "value": str(int(value, 16))})
                elif tag == "0x03" and value in {"00", "01"}:
                    append_event("alarm", {"type": DOOR_STATE_ALARM_TYPE, "value": str(int(value, 16))})
                elif tag == "0x03" and value == "02":
                    append_event("alarm", {"type": OPEN_TIMEOUT_ALARM_TYPE, "value": "1"})
            return normalized

        if command != "0x16":
            return []
        try:
            raw = bytes.fromhex(str(ble_payload.get("dataHex") or "").replace(" ", ""))
        except ValueError:
            return []
        offset = 0
        while offset < len(raw):
            remaining = raw[offset:]
            if len(remaining) < 9:
                break
            credential_length = remaining[1]
            credential_end = 2 + credential_length
            if len(remaining) <= credential_end:
                break
            username_length = remaining[credential_end]
            record_end = credential_end + 1 + username_length + 6
            if len(remaining) < record_end:
                break
            username_start = credential_end + 1
            username_end = username_start + username_length
            append_event(
                "access",
                {
                    "type": remaining[0],
                    "code": remaining[2:credential_end].decode("utf-8", errors="replace"),
                    "name": remaining[username_start:username_end].decode("utf-8", errors="replace"),
                    "result": remaining[username_end + 5],
                },
            )
            offset += record_end
        return normalized

    def _pump_ble_events(self) -> None:
        if not self.uses_ble_events or self.active_ble_session is None:
            return
        poll_events = getattr(self.active_ble_session, "poll_events", None)
        if not callable(poll_events):
            return
        events = poll_events()
        if not isinstance(events, list):
            return
        for event in events:
            if not isinstance(event, dict):
                continue
            for normalized in self._normalize_ble_event(event):
                self.messages.put(normalized)

    def _command_reply_matches(self, item: dict[str, Any], serial_no: str, command: str = "control") -> bool:
        payload = item.get("payload")
        return (
            item.get("topic") == protocol.CMD_REPLY_TOPIC
            and isinstance(payload, dict)
            and self._uuid_matches(payload)
            and payload.get("cmd") == command
            and protocol.serial_matches(serial_no, payload.get("serialNo"))
            and isinstance(payload.get("code"), str)
        )

    def _next_event(self, deadline: float) -> dict[str, Any] | None:
        while True:
            if self.cancel_event.is_set():
                raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
            if self.pending_messages:
                return self.pending_messages.popleft()
            self._pump_ble_events()
            try:
                return self.messages.get_nowait()
            except queue.Empty:
                pass
            remaining = deadline - time.time()
            if remaining <= 0:
                return None
            try:
                interval = 0.05 if self.uses_ble_events else 0.2
                return self.messages.get(timeout=min(interval, max(0.01, remaining)))
            except queue.Empty:
                continue

    def _restore_deferred_events(self, deferred: list[dict[str, Any]]) -> None:
        self.pending_messages.extendleft(reversed(deferred))

    def _ack_event(self, client: Any, item: dict[str, Any]) -> None:
        if item.get("transport") == "ble" or client is None:
            return
        if item.get("_acknowledged"):
            return
        payload = item.get("payload")
        if not isinstance(payload, dict):
            return
        serial_no = payload.get("serialNo")
        command = payload.get("cmd")
        if not isinstance(serial_no, str) or not serial_no or not isinstance(command, str) or not command:
            return
        reply = protocol.event_reply(command, self.device_uuid, serial_no)
        publish_info = client.publish(reply.topic, reply.json(), qos=0)
        wait_for_publish = getattr(publish_info, "wait_for_publish", None)
        if callable(wait_for_publish):
            wait_for_publish(timeout=min(self.event_timeout, 5))
        item["_acknowledged"] = True

    def _wait_password_success_events(self, client: Any) -> list[tuple[str, dict[str, Any]]]:
        deadline = time.time() + self.event_timeout
        matched: dict[str, dict[str, Any]] = {}
        ordered: list[tuple[str, dict[str, Any]]] = []
        deferred: list[dict[str, Any]] = []
        try:
            while time.time() < deadline and len(matched) < 2:
                item = self._next_event(deadline)
                if item is None:
                    break
                if self._access_failure_matches(item):
                    self._ack_event(client, item)
                    payload = item.get("payload") or {}
                    data = payload.get("data") or {}
                    raise PhysicalScenarioError(
                        "PASSWORD_ACCESS_REJECTED",
                        f"机械臂输入密码后收到明确的通行失败上报：result={data.get('result')}",
                        "password_reports",
                    )
                key = "access" if self._access_matches(item) else (
                    "unlock" if self._alarm_matches(item, LOCK_STATE_ALARM_TYPE, STATE_OPEN) else ""
                )
                if not key:
                    if self._same_device_event(item):
                        self._ack_event(client, item)
                    deferred.append(item)
                    continue
                self._ack_event(client, item)
                if key not in matched:
                    matched[key] = item
                    ordered.append((key, item))
        finally:
            self._restore_deferred_events(deferred)
        if "access" not in matched:
            raise PhysicalScenarioError(
                "ACCESS_REPORT_TIMEOUT",
                f"机械臂输入密码后 {self.event_timeout:g} 秒内未收到匹配的密码通行成功上报",
                "password_reports",
            )
        if "unlock" not in matched:
            raise PhysicalScenarioError(
                "LOCK_OPEN_REPORT_TIMEOUT",
                f"密码通行成功后 {self.event_timeout:g} 秒内未收到 {self._event_source_label()} 开锁上报",
                "password_reports",
            )
        return ordered

    def _wait_alarm_event(
        self,
        client: Any,
        *,
        alarm_type: int,
        value: str,
        error_code: str,
        phase: str,
        description: str,
        timeout: float | None = None,
        deadline: float | None = None,
        timing_expectation: str = "",
        not_before: float | None = None,
    ) -> dict[str, Any]:
        started_at = time.time()
        wait_seconds = self.event_timeout if timeout is None else max(0.01, float(timeout))
        effective_deadline = deadline if deadline is not None else started_at + wait_seconds
        deferred: list[dict[str, Any]] = []
        try:
            while True:
                item = self._next_event(effective_deadline)
                if item is None:
                    break
                received_at = float(item.get("receivedAt") or 0)
                if not self._alarm_matches(item, alarm_type, value) or (
                    not_before is not None and received_at < not_before
                ):
                    if self._same_device_event(item):
                        self._ack_event(client, item)
                    deferred.append(item)
                    continue
                self._ack_event(client, item)
                return item
        finally:
            self._restore_deferred_events(deferred)
        raise PhysicalScenarioError(
            error_code,
            (
                f"{description}后未在{timing_expectation}收到对应{self._event_source_label()}上报"
                if timing_expectation
                else f"{description}后 {wait_seconds:g} 秒内未收到对应{self._event_source_label()}上报"
            ),
            phase,
        )

    def _wait_optional_auto_lock_after_close(
        self,
        client: Any,
        *,
        not_before: float,
    ) -> dict[str, Any] | None:
        try:
            return self._wait_alarm_event(
                client,
                alarm_type=LOCK_STATE_ALARM_TYPE,
                value=STATE_CLOSED,
                error_code="AUTO_LOCK_AFTER_CLOSE_NOT_RECEIVED",
                phase="door_lock_observation",
                description="机械臂关门完成",
                timeout=AUTO_LOCK_AFTER_CLOSE_OBSERVATION_SECONDS,
                not_before=not_before,
            )
        except PhysicalScenarioError as exc:
            if exc.code == "AUTO_LOCK_AFTER_CLOSE_NOT_RECEIVED":
                return None
            raise

    def _settle_completed_physical_cycle(self) -> None:
        state_reader = getattr(self.robot, "state", None)
        if callable(state_reader):
            state = state_reader()
            if state.get("moving") or (state.get("workflow") or {}).get("running"):
                raise PhysicalScenarioError(
                    "ROBOT_NOT_IDLE_AFTER_CYCLE",
                    "当前机械臂用例结束时机械臂仍在运动，已阻止下一条用例",
                    "cycle_settle",
                )
        if self.cancel_event.wait(PHYSICAL_CYCLE_SETTLE_SECONDS):
            raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
        if callable(state_reader):
            state = state_reader()
            if state.get("moving") or (state.get("workflow") or {}).get("running"):
                raise PhysicalScenarioError(
                    "ROBOT_NOT_IDLE_AFTER_SETTLE",
                    "机械臂稳定等待结束后仍未空闲，已阻止下一条用例",
                    "cycle_settle",
                )
        self.events.append({"type": "physical_cycle", "status": "settled", "seconds": PHYSICAL_CYCLE_SETTLE_SECONDS})

    def _wait_alarm_type_event(
        self,
        client: Any,
        *,
        alarm_type: int,
        error_code: str,
        phase: str,
        description: str,
        timeout: float | None = None,
        deadline: float | None = None,
        timing_expectation: str = "",
    ) -> dict[str, Any]:
        started_at = time.time()
        wait_seconds = self.event_timeout if timeout is None else max(0.01, float(timeout))
        effective_deadline = deadline if deadline is not None else started_at + wait_seconds
        deferred: list[dict[str, Any]] = []
        try:
            while True:
                item = self._next_event(effective_deadline)
                if item is None:
                    break
                if not self._alarm_type_matches(item, alarm_type):
                    if self._same_device_event(item):
                        self._ack_event(client, item)
                    deferred.append(item)
                    continue
                self._ack_event(client, item)
                return item
        finally:
            self._restore_deferred_events(deferred)
        raise PhysicalScenarioError(
            error_code,
            (
                f"{description}后未在{timing_expectation}收到对应上报 alarm(type={alarm_type})"
                if timing_expectation
                else f"{description}后 {wait_seconds:g} 秒内未收到对应上报 alarm(type={alarm_type})"
            ),
            phase,
        )

    def _observe_auto_lock_disabled(
        self,
        client: Any,
        *,
        unlock_event: dict[str, Any],
        deadline: float,
    ) -> float:
        """Verify no lock-close report occurs before the disabled-lock observation ends."""
        try:
            unlock_received_at = float(unlock_event["receivedAt"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PhysicalScenarioError(
                "AUTO_LOCK_DISABLED_TIMESTAMP_MISSING",
                "开锁上报缺少有效接收时间，无法验证关闭自动关锁是否生效",
                "auto_lock_disabled_observation",
            ) from exc

        deferred: list[dict[str, Any]] = []
        try:
            while True:
                item = self._next_event(deadline)
                if item is None:
                    break
                if self._alarm_matches(item, LOCK_STATE_ALARM_TYPE, STATE_CLOSED):
                    self._ack_event(client, item)
                    try:
                        elapsed = max(0.0, float(item["receivedAt"]) - unlock_received_at)
                    except (KeyError, TypeError, ValueError):
                        elapsed = 0.0
                    self.actions.append(
                        {
                            "name": "MQTT 非预期自动关锁上报",
                            "status": "failed",
                            "topic": item.get("topic"),
                            "payload": item.get("payload"),
                            "autoLockEnabled": 0,
                            "elapsedSinceUnlockMs": int(elapsed * 1000),
                        }
                    )
                    raise PhysicalScenarioError(
                        "AUTO_LOCK_DISABLED_UNEXPECTED_REPORT",
                        f"自动关锁已关闭，但开锁后约 {elapsed:.2f} 秒收到了关锁上报 alarm(type=1,value=0)",
                        "auto_lock_disabled_observation",
                    )
                if self._same_device_event(item):
                    self._ack_event(client, item)
                deferred.append(item)
        finally:
            self._restore_deferred_events(deferred)
        return max(0.0, deadline - unlock_received_at)

    def _wait_silence(self, client: Any) -> None:
        deadline = time.time() + self.silence_timeout
        observed: list[dict[str, Any]] = []
        while time.time() < deadline:
            item = self._next_event(deadline)
            if item is None:
                break
            if not self._same_device_event(item):
                continue
            self._ack_event(client, item)
            observed.append(item)
            payload = item.get("payload") or {}
            data = payload.get("data") or {}
            password_success = self._access_matches(item)
            lock_open = self._alarm_matches(item, LOCK_STATE_ALARM_TYPE, STATE_OPEN)
            forbidden = self.silence_policy == "all" or password_success or lock_open
            if forbidden:
                detail = f"cmd={payload.get('cmd')}, data={json.dumps(data, ensure_ascii=False)}"
                code = "KEYBOARD_DISABLED_REPORT_RECEIVED" if self.silence_policy == "all" else "DELETED_PASSWORD_STILL_VALID"
                raise PhysicalScenarioError(
                    code,
                    f"输入密码后本应无有效上报，但收到了 {detail}",
                    "silence_observation",
                )
            if payload.get("cmd") == "access":
                self._record_report_action(self._report_name("密码拒绝上报"), item)
        self.actions.append(
            {
                "name": f"观察 {self.silence_timeout:g} 秒未收到密码成功或开锁上报",
                "status": "passed",
                "observedReports": len(observed),
            }
        )

    def _wait_password_rejected(self, client: Any) -> dict[str, Any]:
        deadline = time.time() + self.event_timeout
        while time.time() < deadline:
            item = self._next_event(deadline)
            if item is None:
                break
            if not self._same_device_event(item):
                continue
            self._ack_event(client, item)
            if self._access_matches(item) or self._alarm_matches(item, LOCK_STATE_ALARM_TYPE, STATE_OPEN):
                payload = item.get("payload") or {}
                data = payload.get("data") or {}
                context = self.rejection_reason or "密码已删除"
                raise PhysicalScenarioError(
                    "PERMISSION_RESTRICTION_BYPASSED" if self.rejection_reason else "DELETED_PASSWORD_STILL_VALID",
                    f"{context}，但密码仍产生有效通行或开锁上报：cmd={payload.get('cmd')}, data={json.dumps(data, ensure_ascii=False)}",
                    "password_rejected_report",
                )
            if self._access_failure_matches(item):
                return item
        context = self.rejection_reason or "输入已删除密码"
        raise PhysicalScenarioError(
            "PERMISSION_REJECTION_REPORT_TIMEOUT" if self.rejection_reason else "DELETED_PASSWORD_FAILURE_REPORT_TIMEOUT",
            f"{context}后 {self.event_timeout:g} 秒内未收到匹配的通行失败上报 access(type=0,result!=0,code={self.password})",
            "password_rejected_report",
        )

    def _publish_control_and_wait(
        self,
        client: Any,
        *,
        command: int,
        alarm_value: str,
        action_name: str,
        alarm_name: str,
    ) -> None:
        payload = protocol.build_message("control", self.device_uuid, {"command": command})
        protocol.validate_cmd_request(payload)
        message = protocol.MqttMessage(protocol.command_topic(self.device_uuid), payload)
        started_at = time.time()
        send_action = {
            "kind": "mqttSend",
            "name": action_name,
            "status": "running",
            "topic": message.topic,
            "payload": message.payload,
            "received": [],
            "elapsedMs": 0,
        }
        self.actions.append(send_action)
        publish_info = client.publish(message.topic, message.json(), qos=0)
        wait_for_publish = getattr(publish_info, "wait_for_publish", None)
        if callable(wait_for_publish):
            wait_for_publish(timeout=min(self.event_timeout, 5))

        deadline = time.time() + self.event_timeout
        command_reply: dict[str, Any] | None = None
        alarm_event: dict[str, Any] | None = None
        deferred: list[dict[str, Any]] = []
        try:
            while time.time() < deadline and (command_reply is None or alarm_event is None):
                item = self._next_event(deadline)
                if item is None:
                    break
                if self._command_reply_matches(item, message.payload["serialNo"]):
                    reply_payload = item.get("payload") or {}
                    send_action["received"].append(item)
                    send_action["elapsedMs"] = int((time.time() - started_at) * 1000)
                    if reply_payload.get("code") != protocol.SUCCESS_CODE:
                        send_action["status"] = "failed"
                        raise PhysicalScenarioError(
                            "REMOTE_CONTROL_REJECTED",
                            f"{action_name}返回失败 code={reply_payload.get('code')}",
                            "remote_control",
                        )
                    command_reply = item
                    send_action["status"] = "passed"
                    continue
                if self._alarm_matches(item, LOCK_STATE_ALARM_TYPE, alarm_value):
                    self._ack_event(client, item)
                    alarm_event = item
                    self._record_report_action(alarm_name, item)
                    continue
                if self._same_device_event(item):
                    self._ack_event(client, item)
                deferred.append(item)
        finally:
            self._restore_deferred_events(deferred)

        if command_reply is None:
            send_action["status"] = "failed"
            send_action["elapsedMs"] = int((time.time() - started_at) * 1000)
            raise PhysicalScenarioError(
                "REMOTE_CONTROL_REPLY_TIMEOUT",
                f"{action_name}后 {self.event_timeout:g} 秒内未收到成功回复",
                "remote_control",
            )
        if alarm_event is None:
            state_name = "开锁" if alarm_value == STATE_OPEN else "关锁"
            raise PhysicalScenarioError(
                "REMOTE_LOCK_REPORT_TIMEOUT",
                f"{action_name}成功，但 {self.event_timeout:g} 秒内未收到{state_name}上报",
                "remote_control",
            )
        send_action["status"] = "passed"

    def _publish_mqtt_command_and_wait(
        self,
        client: Any,
        *,
        command: str,
        data: Any,
        action_name: str,
    ) -> dict[str, Any]:
        message = protocol.cmd_request(command, self.device_uuid, data)
        started_at = time.time()
        send_action = {
            "kind": "mqttSend",
            "name": action_name,
            "status": "running",
            "topic": message.topic,
            "payload": message.payload,
            "received": [],
            "elapsedMs": 0,
        }
        self.actions.append(send_action)
        publish_info = client.publish(message.topic, message.json(), qos=0)
        wait_for_publish = getattr(publish_info, "wait_for_publish", None)
        if callable(wait_for_publish):
            wait_for_publish(timeout=min(self.event_timeout, 5))

        deadline = time.time() + self.event_timeout
        deferred: list[dict[str, Any]] = []
        try:
            while time.time() < deadline:
                item = self._next_event(deadline)
                if item is None:
                    break
                if self._command_reply_matches(item, message.payload["serialNo"], command):
                    reply_payload = item.get("payload") or {}
                    send_action["received"].append(item)
                    send_action["elapsedMs"] = int((time.time() - started_at) * 1000)
                    if reply_payload.get("code") != protocol.SUCCESS_CODE:
                        send_action["status"] = "failed"
                        raise PhysicalScenarioError(
                            "MQTT_UNLOCK_CONFIG_REJECTED",
                            f"{action_name}返回失败 code={reply_payload.get('code')}",
                            "mqtt_unlock_config",
                        )
                    send_action["status"] = "passed"
                    return item
                if self._same_device_event(item):
                    self._ack_event(client, item)
                deferred.append(item)
        finally:
            self._restore_deferred_events(deferred)
        send_action["status"] = "failed"
        send_action["elapsedMs"] = int((time.time() - started_at) * 1000)
        raise PhysicalScenarioError(
            "MQTT_UNLOCK_CONFIG_REPLY_TIMEOUT",
            f"{action_name}后 {self.event_timeout:g} 秒内未收到成功回复",
            "mqtt_unlock_config",
        )

    @staticmethod
    def _ble_payload_for_command(result: dict[str, Any], command: int) -> dict[str, Any] | None:
        expected = f"0x{command:02X}"
        for message in result.get("received") or []:
            payload = message.get("payload") if isinstance(message, dict) else None
            if isinstance(payload, dict) and str(payload.get("command") or "").upper() == expected.upper():
                return payload
        return None

    def _run_ble_command(
        self,
        ble_session: Any,
        frame: ble_protocol.BleFrame,
        *,
        action_name: str,
        error_code: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            ensure_healthy = getattr(ble_session, "ensure_healthy", None)
            if callable(ensure_healthy):
                ensure_healthy()
            result = ble_session.write_and_wait(frame, float(self.ble_config.get("timeout") or 5))
        except Exception as exc:
            raise PhysicalScenarioError(error_code, f"{action_name}失败：{exc}", "ble_command") from exc
        action = {
            "kind": "ble",
            "name": action_name,
            "status": "running",
            "topic": (result.get("published") or {}).get("topic") or "BLE GATT Write",
            "payload": (result.get("published") or {}).get("payload") or ble_protocol.frame_summary(frame),
            "replyTopic": result.get("replyTopic") or "BLE Notify",
            "received": result.get("received") or [],
            "elapsedMs": int(result.get("elapsedMs") or 0),
        }
        self.actions.append(action)
        payload = self._ble_payload_for_command(result, frame.command)
        if payload is None:
            action["status"] = "failed"
            raise PhysicalScenarioError(
                f"{error_code}_REPLY_TIMEOUT",
                f"{action_name}后未收到命令 0x{frame.command:02X} 的 BLE Notify",
                "ble_command",
            )
        if str(payload.get("status") or "").upper() != "0X00":
            action["status"] = "failed"
            raise PhysicalScenarioError(
                f"{error_code}_REJECTED",
                f"{action_name}返回失败 status={payload.get('status')}",
                "ble_command",
            )
        action["status"] = "passed"
        return result, payload

    def _query_ble_lock_status(self, ble_session: Any, expected_value: str, action_name: str) -> None:
        frame = ble_protocol.BleFrame(command=0x01, data=bytes.fromhex("0600"), header=b"")
        _result, payload = self._run_ble_command(
            ble_session,
            frame,
            action_name=action_name,
            error_code="BLE_LOCK_STATUS_QUERY_FAILED",
        )
        expected = expected_value.replace(" ", "").upper()
        actual = next(
            (
                str(item.get("valueHex") or "").replace(" ", "").upper()
                for item in payload.get("tlv") or []
                if str(item.get("tag") or "").upper() == "0X06"
            ),
            "",
        )
        if actual != expected:
            raise PhysicalScenarioError(
                "BLE_LOCK_STATUS_MISMATCH",
                f"{action_name}状态不符，期望 0x{expected}，实际 0x{actual or '缺失'}",
                "ble_lock_status",
            )

    @staticmethod
    def _door_unlock_config_value(reply: dict[str, Any]) -> Any:
        payload = reply.get("payload") if isinstance(reply, dict) else None
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return None
        door_info = data.get("doorInfo")
        if isinstance(door_info, dict):
            return door_info.get("unlock")
        return data.get("unlock")

    def _run_ble_one_key_unlock_cycle(self, client: Any, ble_session: Any) -> None:
        digit = self.physical_digit
        self._set_phase("ble_one_key_unlock", f"发送数字 {digit} 对应的一键开锁 BLE 指令并等待成功回复")
        self._run_ble_command(
            ble_session,
            ble_protocol.smartlock_one_key_unlock_frame(),
            action_name=f"BLE 一键开锁准备数字 {digit}",
            error_code="BLE_ONE_KEY_UNLOCK_FAILED",
        )

        press_boundary = time.time()
        self._set_phase("digit_press", f"BLE 返回成功，机械臂正在按数字 {digit}")
        try:
            press_result = self.robot.run_key_sequence([digit], self.cancel_event)
        except PhysicalScenarioError as exc:
            if exc.code == "CANCELLED":
                raise
            code = "DIGIT_KEY_LOAD_EXCEEDED" if exc.code == "ROBOT_LOAD_EXCEEDED" else "DIGIT_KEY_FAILED"
            raise PhysicalScenarioError(
                code,
                f"BLE 一键开锁返回成功，但机械臂按数字 {digit} 失败：{exc}",
                "digit_press",
                peak_load=exc.peak_load,
            ) from exc
        press_action = {"status": "passed", **press_result.as_dict()}
        press_action["name"] = f"按数字 {digit}"
        self.actions.append(press_action)
        self.safe_recovery_required = True

        self._set_phase("unlock_report", f"等待数字 {digit} 触发的 BLE Notify 开锁上报")
        unlock_event = self._wait_alarm_event(
            client,
            alarm_type=LOCK_STATE_ALARM_TYPE,
            value=STATE_OPEN,
            error_code="ONE_KEY_UNLOCK_REPORT_TIMEOUT",
            phase="unlock_report",
            description=f"机械臂按数字 {digit}",
            not_before=press_boundary,
        )
        self._record_report_action("BLE Notify 开锁上报", unlock_event)
        self._query_ble_lock_status(ble_session, "01", "BLE 查询确认锁体已开锁")
        self.safe_recovery_required = True
        close_boundary = self._run_ble_robot_open_close_cycle(
            client,
            open_load_message=f"数字 {digit} 已触发开锁，但机械臂开门负载超限",
            close_load_message=f"数字 {digit} 开门后机械臂关门负载超限",
        )
        if not self._accept_auto_lock_after_close(client, close_boundary, skip_action="设备已经自动关锁，跳过锁定键"):
            self._press_lock_key_after_digit(client, digit)
        self._finish_ble_physical_cycle(ble_session)

    def _run_ble_remote_door_cycle(self, client: Any, ble_session: Any) -> None:
        self._send_ble_remote_unlock(client, ble_session)
        self.safe_recovery_required = True
        close_boundary = self._run_ble_robot_open_close_cycle(
            client,
            open_load_message="BLE 已远程开锁，但机械臂开门负载超限",
            close_load_message="BLE 远程开锁后机械臂关门负载超限",
        )
        if self._accept_auto_lock_after_close(client, close_boundary):
            self._send_ble_remote_unlock(client, ble_session, repeated=True)
        self._send_ble_remote_lock(client, ble_session)
        self._finish_ble_physical_cycle(ble_session)

    def _run_ble_robot_open_close_cycle(
        self,
        client: Any,
        *,
        open_load_message: str,
        close_load_message: str,
    ) -> float:
        open_boundary = self._run_robot_workflow(
            workflow=self.open_workflow,
            phase="door_open",
            phase_message="机械臂正在执行开门轨迹并监控负载",
            load_error_code="DOOR_OPEN_LOAD_EXCEEDED",
            load_error_message=open_load_message,
        )
        self._wait_and_record_door_state(
            client,
            value=STATE_OPEN,
            not_before=open_boundary,
            error_code="DOOR_OPEN_REPORT_TIMEOUT",
            phase="door_open_report",
            description="机械臂开门完成",
            report_name=self._report_name("开门上报"),
        )
        close_boundary = self._run_robot_workflow(
            workflow=self.close_workflow,
            phase="door_close",
            phase_message="机械臂正在执行关门轨迹并监控负载",
            load_error_code="DOOR_CLOSE_LOAD_EXCEEDED",
            load_error_message=close_load_message,
        )
        self._wait_and_record_door_state(
            client,
            value=STATE_CLOSED,
            not_before=close_boundary,
            error_code="DOOR_CLOSE_REPORT_TIMEOUT",
            phase="door_close_report",
            description="机械臂关门完成",
            report_name=self._report_name("关门上报"),
        )
        return close_boundary

    def _run_robot_workflow(
        self,
        *,
        workflow: str,
        phase: str,
        phase_message: str,
        load_error_code: str,
        load_error_message: str,
    ) -> float:
        boundary = time.time()
        self._set_phase(phase, phase_message)
        try:
            result = self.robot.run_saved_workflow(workflow, self.cancel_event)
        except PhysicalScenarioError as exc:
            if exc.code == "ROBOT_LOAD_EXCEEDED":
                raise PhysicalScenarioError(
                    load_error_code,
                    f"{load_error_message}：{exc}",
                    phase,
                    peak_load=exc.peak_load,
                ) from exc
            raise
        self.actions.append({"status": "passed", **result.as_dict()})
        return boundary

    def _wait_and_record_door_state(
        self,
        client: Any,
        *,
        value: str,
        not_before: float,
        error_code: str,
        phase: str,
        description: str,
        report_name: str,
    ) -> dict[str, Any]:
        event = self._wait_alarm_event(
            client,
            alarm_type=DOOR_STATE_ALARM_TYPE,
            value=value,
            error_code=error_code,
            phase=phase,
            description=description,
            not_before=not_before,
        )
        self._record_report_action(report_name, event)
        return event

    def _accept_auto_lock_after_close(
        self,
        client: Any,
        close_boundary: float,
        *,
        skip_action: str = "",
    ) -> bool:
        self._set_phase("door_lock_observation", "检查关门后设备是否已经自动关锁")
        event = self._wait_optional_auto_lock_after_close(client, not_before=close_boundary)
        if event is None:
            return False
        self._record_report_action(self._report_name("自动关锁上报"), event)
        if skip_action:
            self.actions.append({"kind": "decision", "name": skip_action, "status": "passed"})
        return True

    def _press_lock_key_after_digit(self, client: Any, digit: str) -> None:
        lock_boundary = time.time()
        self._set_phase("door_lock", "设备尚未自动关锁，机械臂正在按下锁定键")
        try:
            result = self.robot.run_key_sequence(["锁定"], self.cancel_event)
        except PhysicalScenarioError as exc:
            if exc.code == "CANCELLED":
                raise
            code = "LOCK_KEY_LOAD_EXCEEDED" if exc.code == "ROBOT_LOAD_EXCEEDED" else "LOCK_KEY_FAILED"
            raise PhysicalScenarioError(
                code,
                f"数字 {digit} 关门完成，但机械臂按锁定键失败：{exc}",
                "door_lock",
                peak_load=exc.peak_load,
            ) from exc
        action = {"status": "passed", **result.as_dict(), "name": "关门后按锁定键"}
        self.actions.append(action)
        event = self._wait_alarm_event(
            client,
            alarm_type=LOCK_STATE_ALARM_TYPE,
            value=STATE_CLOSED,
            error_code="LOCK_CLOSE_REPORT_TIMEOUT",
            phase="door_lock_report",
            description="机械臂点击锁定键",
            not_before=lock_boundary,
        )
        self._record_report_action(self._report_name("关锁上报"), event)

    def _send_ble_remote_unlock(self, client: Any, ble_session: Any, *, repeated: bool = False) -> None:
        unlock_boundary = time.time()
        phase_text = "自动关锁后重新发送 BLE 远程开锁" if repeated else "发送 BLE 远程开锁并等待成功回复"
        action_name = "BLE 自动关锁后重新远程开锁" if repeated else "BLE 远程开锁"
        self._set_phase("ble_remote_unlock", phase_text)
        self._run_ble_command(
            ble_session,
            ble_protocol.BleFrame(command=0x06, data=ble_protocol.tlv(0x01, 0x01), header=b""),
            action_name=action_name,
            error_code="BLE_REMOTE_UNLOCK_FAILED",
        )
        unlock_event = self._wait_alarm_event(
            client,
            alarm_type=LOCK_STATE_ALARM_TYPE,
            value=STATE_OPEN,
            error_code="BLE_REMOTE_UNLOCK_REPORT_TIMEOUT",
            phase="unlock_report",
            description=action_name,
            not_before=unlock_boundary,
        )
        report_name = self._report_name("重新开锁上报" if repeated else "开锁上报")
        self._record_report_action(report_name, unlock_event)
        query_name = "BLE 查询确认重新开锁成功" if repeated else "BLE 查询确认锁体已开锁"
        self._query_ble_lock_status(ble_session, "01", query_name)

    def _send_ble_remote_lock(self, client: Any, ble_session: Any) -> None:
        lock_boundary = time.time()
        self._set_phase("ble_remote_lock", "发送 BLE 远程关锁并等待成功回复")
        self._run_ble_command(
            ble_session,
            ble_protocol.BleFrame(command=0x06, data=ble_protocol.tlv(0x01, 0x02), header=b""),
            action_name="BLE 远程关锁",
            error_code="BLE_REMOTE_LOCK_FAILED",
        )
        event = self._wait_alarm_event(
            client,
            alarm_type=LOCK_STATE_ALARM_TYPE,
            value=STATE_CLOSED,
            error_code="BLE_REMOTE_LOCK_REPORT_TIMEOUT",
            phase="lock_report",
            description="BLE 远程关锁",
            not_before=lock_boundary,
        )
        self._record_report_action(self._report_name("关锁上报"), event)

    def _finish_ble_physical_cycle(self, ble_session: Any) -> None:
        self.safe_recovery_required = False
        self._query_ble_lock_status(ble_session, "00", "BLE 查询确认锁体已关锁")
        self._set_phase("cycle_settle", "确认机械臂空闲并等待设备状态稳定")
        self._settle_completed_physical_cycle()

    def _record_report_action(self, name: str, event: dict[str, Any]) -> None:
        self.actions.append(
            {
                "name": name,
                "status": "passed",
                "topic": event.get("topic"),
                "payload": event.get("blePayload") if event.get("transport") == "ble" else event.get("payload"),
                "kind": "bleEvent" if event.get("transport") == "ble" else "mqttEvent",
            }
        )

    def _append_safety_recovery_action(self, action: dict[str, Any]) -> None:
        normalized = {"kind": "safetyRecovery", **action}
        self.actions.append(normalized)
        self.safety_recovery["actions"].append(normalized)

    def _run_safety_recovery(self, client: Any) -> None:
        self.safety_recovery = {
            "attempted": True,
            "status": "running",
            "message": "机械臂开门阶段失败，正在自动关门并锁定",
            "actions": [],
        }
        self._set_phase("safety_recovery", self.safety_recovery["message"])
        recovery_cancel = threading.Event()
        report_timeout = min(self.event_timeout, 5.0)
        try:
            self.robot.stop_workflow()
        except Exception:
            pass

        try:
            close_result = self.robot.run_saved_workflow(self.close_workflow, recovery_cancel)
            close_action = {"status": "passed", **close_result.as_dict()}
            close_action["name"] = "失败恢复：执行关门轨迹"
            self._append_safety_recovery_action(close_action)
        except Exception as exc:
            self._append_safety_recovery_action(
                {"name": "失败恢复：执行关门轨迹", "status": "failed", "error": str(exc)}
            )
            self.safety_recovery["status"] = "failed"
            self.safety_recovery["message"] = f"失败后自动恢复未完成：关门轨迹失败：{exc}"
            return

        confirmations: list[str] = []
        try:
            door_close_event = self._wait_alarm_event(
                client,
                alarm_type=DOOR_STATE_ALARM_TYPE,
                value=STATE_CLOSED,
                error_code="RECOVERY_DOOR_CLOSE_REPORT_TIMEOUT",
                phase="safety_recovery",
                description="失败恢复关门完成",
                timeout=report_timeout,
            )
            self._append_safety_recovery_action(
                {
                    "name": f"失败恢复：{self._report_name('关门上报')}",
                    "status": "passed",
                    "kind": "bleEvent" if door_close_event.get("transport") == "ble" else "mqttEvent",
                    "topic": door_close_event.get("topic"),
                    "payload": (
                        door_close_event.get("blePayload")
                        if door_close_event.get("transport") == "ble"
                        else door_close_event.get("payload")
                    ),
                }
            )
            confirmations.append("关门")
        except PhysicalScenarioError as exc:
            self._append_safety_recovery_action(
                {"name": f"失败恢复：{self._report_name('关门上报')}", "status": "warning", "error": str(exc)}
            )

        try:
            lock_result = self.robot.run_key_sequence(["锁定"], recovery_cancel)
            lock_action = {"status": "passed", **lock_result.as_dict()}
            lock_action["name"] = "失败恢复：点击锁定键"
            self._append_safety_recovery_action(lock_action)
            self.safe_recovery_required = False
        except Exception as exc:
            self._append_safety_recovery_action(
                {"name": "失败恢复：点击锁定键", "status": "failed", "error": str(exc)}
            )
            self.safety_recovery["status"] = "failed"
            self.safety_recovery["message"] = f"失败后已执行关门轨迹，但点击锁定键失败：{exc}"
            return

        try:
            lock_close_event = self._wait_alarm_event(
                client,
                alarm_type=LOCK_STATE_ALARM_TYPE,
                value=STATE_CLOSED,
                error_code="RECOVERY_LOCK_CLOSE_REPORT_TIMEOUT",
                phase="safety_recovery",
                description="失败恢复点击锁定键",
                timeout=report_timeout,
            )
            self._append_safety_recovery_action(
                {
                    "name": f"失败恢复：{self._report_name('关锁上报')}",
                    "status": "passed",
                    "kind": "bleEvent" if lock_close_event.get("transport") == "ble" else "mqttEvent",
                    "topic": lock_close_event.get("topic"),
                    "payload": (
                        lock_close_event.get("blePayload")
                        if lock_close_event.get("transport") == "ble"
                        else lock_close_event.get("payload")
                    ),
                }
            )
            confirmations.append("关锁")
        except PhysicalScenarioError as exc:
            self._append_safety_recovery_action(
                {"name": f"失败恢复：{self._report_name('关锁上报')}", "status": "warning", "error": str(exc)}
            )

        if len(confirmations) == 2:
            self.safety_recovery["status"] = "passed"
            self.safety_recovery["message"] = "失败后已自动执行关门轨迹、点击锁定键，并确认关门和关锁上报"
        else:
            missing = "、".join(item for item in ["关门", "关锁"] if item not in confirmations)
            self.safety_recovery["status"] = "action_completed"
            self.safety_recovery["message"] = f"失败后已执行关门轨迹并点击锁定键，但未确认{missing}上报"

    def _wait_subscription(self, timeout: float = 5.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.cancel_event.is_set():
                raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
            if self.subscribed.wait(timeout=min(0.1, max(0.0, deadline - time.time()))):
                return
        raise PhysicalScenarioError(
            "MQTT_SUBSCRIBE_TIMEOUT",
            "MQTT 通行上报订阅未确认，已取消机械臂动作",
            "mqtt_subscribe",
        )

    def run(self) -> None:
        client = None
        ble_session = None
        borrowed_ble_session = bool(self.ble_config.get("sessionId"))
        shared_hub: SharedPhysicalMqttHub | None = None
        shared_listener_token = ""
        owns_client = False
        try:
            self.status_name = "running"
            password_keys = (
                [self.physical_digit]
                if self.scenario == SCENARIO_BLE_ONE_KEY_UNLOCK
                else list(self.password) + ["OK"]
                if self.scenario not in {SCENARIO_REMOTE_DOOR, SCENARIO_BLE_REMOTE_DOOR}
                else []
            )
            requires_lock_key = self.scenario in {
                SCENARIO_PASSWORD_DOOR,
                SCENARIO_OPEN_TIMEOUT,
                SCENARIO_REMOTE_DOOR,
                SCENARIO_BLE_ONE_KEY_UNLOCK,
                SCENARIO_BLE_REMOTE_DOOR,
            } or (
                self.scenario == SCENARIO_AUTO_LOCK and not self.auto_lock_enabled
            )
            required_keys = password_keys + (["锁定"] if requires_lock_key else [])
            required_workflows = (
                [self.open_workflow, self.close_workflow]
                if self.scenario in {
                    SCENARIO_PASSWORD_DOOR,
                    SCENARIO_REMOTE_DOOR,
                    SCENARIO_AUTO_LOCK,
                    SCENARIO_BLE_ONE_KEY_UNLOCK,
                    SCENARIO_BLE_REMOTE_DOOR,
                }
                else []
            )
            self._set_phase("preflight", "检查机械臂连接、标定和当前场景所需流程")
            preflight = self.robot.preflight(required_keys, required_workflows)
            self.actions.append(
                {
                    "name": "机械臂预检",
                    "status": "passed",
                    "loadLimit": (preflight.get("motion") or {}).get("load_limit"),
                }
            )

            broker = self.request.get("broker") or {}
            if not self.uses_ble_events:
                self._set_phase("mqtt_subscribe", "订阅 MQTT 命令回复及物理闭环上报")
                if self.use_shared_mqtt_hub:
                    shared_hub = self.mqtt_hub or get_shared_physical_mqtt_hub(broker)
                    shared_listener_token = shared_hub.add_listener(self._accept_mqtt_item)
                    shared_hub.wait_ready(self.cancel_event, timeout=10)
                    self.events.append(
                        {
                            "type": "shared_mqtt_listener",
                            "listenerId": shared_hub.listener_id,
                            "subscriptions": [protocol.EVENT_TOPIC, protocol.CMD_REPLY_TOPIC],
                        }
                    )
                    client = shared_hub
                else:
                    owns_client = True
                    client = self.mqtt_factory()
                    username = broker.get("username") or None
                    if username:
                        client.username_pw_set(username, broker.get("password") or None)
                    client.on_connect = self._on_connect
                    client.on_subscribe = self._on_subscribe
                    client.on_message = self._on_message
                    client.connect(
                        str(broker.get("host")),
                        int(broker.get("port") or 1883),
                        keepalive=int(broker.get("keepalive") or 30),
                    )
                    client.loop_start()
                    self._wait_subscription()

            if self.uses_ble_events:
                self._set_phase(
                    "ble_connect",
                    "复用批次 BLE 连接并检查心跳" if borrowed_ble_session else "连接 BLE、订阅 Notify、完成认证并启动 15 秒心跳",
                )
                try:
                    ble_session = self.ble_factory(self.ble_config)
                    ble_status = ble_session.status()
                except Exception as exc:
                    raise PhysicalScenarioError(
                        "BLE_CONNECT_OR_AUTH_FAILED",
                        f"BLE 连接或认证失败，机械臂未动作：{exc}",
                        "ble_connect",
                    ) from exc
                if not ble_status.get("connected") or not ble_status.get("authenticated"):
                    raise PhysicalScenarioError(
                        "BLE_CONNECT_OR_AUTH_FAILED",
                        "BLE 未同时满足已连接和已认证，机械臂未动作",
                        "ble_connect",
                    )
                self.actions.append(
                    {
                        "kind": "bleConnection",
                        "name": "复用批次 BLE 连接" if borrowed_ble_session else "连接并认证 BLE",
                        "status": "passed",
                        "reused": borrowed_ble_session,
                        "address": ble_status.get("address") or "",
                        "heartbeatIntervalSeconds": ble_status.get("heartbeatIntervalSeconds") or 15,
                    }
                )
                self.events.append(
                    {
                        "type": "ble_session",
                        "status": "reused" if borrowed_ble_session else "authenticated",
                        "address": ble_status.get("address") or "",
                        "heartbeatIntervalSeconds": ble_status.get("heartbeatIntervalSeconds") or 15,
                    }
                )
                self.active_ble_session = ble_session
                clear_events = getattr(ble_session, "clear_events", None)
                if callable(clear_events):
                    clear_events()

            if self.scenario in {SCENARIO_BLE_ONE_KEY_UNLOCK, SCENARIO_BLE_REMOTE_DOOR}:
                if self.scenario == SCENARIO_BLE_ONE_KEY_UNLOCK:
                    self._run_ble_one_key_unlock_cycle(client, ble_session)
                    completed_message = (
                        f"数字 {self.physical_digit}：BLE 一键开锁、BLE Notify 上报和机械臂开门关门关锁全部通过"
                    )
                else:
                    self._run_ble_remote_door_cycle(client, ble_session)
                    completed_message = "BLE 远程开锁、机械臂开门关门、BLE 远程关锁全部通过"
                self.status_name = "passed"
                self._set_phase("completed", completed_message)
                return

            if self.scenario == SCENARIO_REMOTE_DOOR:
                self._set_phase("remote_open", "发送远程开门并等待成功回复和开锁上报")
                self._publish_control_and_wait(
                    client,
                    command=1,
                    alarm_value=STATE_OPEN,
                    action_name="发送远程开门",
                    alarm_name="MQTT 开锁上报",
                )

                self.safe_recovery_required = True
                self._set_phase("door_open", "机械臂正在执行开门轨迹并监控负载")
                try:
                    open_result = self.robot.run_saved_workflow(self.open_workflow, self.cancel_event)
                except PhysicalScenarioError as exc:
                    if exc.code == "ROBOT_LOAD_EXCEEDED":
                        raise PhysicalScenarioError(
                            "DOOR_OPEN_LOAD_EXCEEDED",
                            f"远程开门指令成功且锁已开，但机械臂开门负载超限：{exc}",
                            "door_open",
                            peak_load=exc.peak_load,
                        ) from exc
                    raise
                self.actions.append({"status": "passed", **open_result.as_dict()})
                self._set_phase("door_open_report", "等待 MQTT 开门上报")
                door_open_event = self._wait_alarm_event(
                    client,
                    alarm_type=DOOR_STATE_ALARM_TYPE,
                    value=STATE_OPEN,
                    error_code="DOOR_OPEN_REPORT_TIMEOUT",
                    phase="door_open_report",
                    description="机械臂开门完成",
                )
                self._record_report_action("MQTT 开门上报", door_open_event)

                self._set_phase("door_close", "机械臂正在执行关门轨迹并监控负载")
                try:
                    close_result = self.robot.run_saved_workflow(self.close_workflow, self.cancel_event)
                except PhysicalScenarioError as exc:
                    if exc.code == "ROBOT_LOAD_EXCEEDED":
                        raise PhysicalScenarioError(
                            "DOOR_CLOSE_LOAD_EXCEEDED",
                            f"远程开门后机械臂关门负载超限：{exc}",
                            "door_close",
                            peak_load=exc.peak_load,
                        ) from exc
                    raise
                self.actions.append({"status": "passed", **close_result.as_dict()})
                self._set_phase("door_close_report", "等待 MQTT 关门上报")
                door_close_event = self._wait_alarm_event(
                    client,
                    alarm_type=DOOR_STATE_ALARM_TYPE,
                    value=STATE_CLOSED,
                    error_code="DOOR_CLOSE_REPORT_TIMEOUT",
                    phase="door_close_report",
                    description="机械臂关门完成",
                )
                self._record_report_action("MQTT 关门上报", door_close_event)

                self._set_phase("remote_close", "发送远程关门并等待成功回复和关锁上报")
                self._publish_control_and_wait(
                    client,
                    command=2,
                    alarm_value=STATE_CLOSED,
                    action_name="发送远程关门",
                    alarm_name="MQTT 关锁上报",
                )
                self.safe_recovery_required = False
                self.status_name = "passed"
                self._set_phase("completed", "远程开门、机械臂开门关门和远程关门全部闭环成功")
                return

            self._set_phase("password_input", "机械臂正在动态输入密码并点击 OK")
            password_result = self.robot.run_key_sequence(password_keys, self.cancel_event)
            self.actions.append({"status": "passed", **password_result.as_dict()})

            if self.scenario == SCENARIO_PASSWORD_REJECTED:
                context = self.rejection_reason or "密码已删除并回查不存在"
                self._set_phase(
                    "password_rejected_report",
                    f"等待权限拒绝对应的 {self._event_source_label()} 通行失败上报：{context}",
                )
                rejected_event = self._wait_password_rejected(client)
                report_name = self._report_name(
                    "权限限制通行失败上报" if self.rejection_reason else "已删除密码通行失败上报"
                )
                self._record_report_action(report_name, rejected_event)
                self.status_name = "passed"
                self._set_phase("completed", f"{context}，机械臂输入密码并收到匹配的通行失败上报")
                return

            if self.scenario == SCENARIO_PASSWORD_SILENT:
                self._set_phase("silence_observation", f"观察 {self.silence_timeout:g} 秒确认密码输入没有产生有效上报")
                self._wait_silence(client)
                self.status_name = "passed"
                message = (
                    "键盘关闭后输入密码和 OK 未产生任何通行或告警上报"
                    if self.silence_policy == "all"
                    else "密码删除后输入相同密码未产生通行成功或开锁上报"
                )
                self._set_phase("completed", message)
                return

            self._set_phase(
                "password_reports",
                f"等待 {self._event_source_label()} 密码通行成功和开锁上报",
            )
            password_reports = self._wait_password_success_events(client)
            unlock_event = next(event for report_type, event in password_reports if report_type == "unlock")
            for report_type, event in password_reports:
                self._record_report_action(
                    self._report_name("密码通行上报" if report_type == "access" else "开锁上报"),
                    event,
                )

            if self.scenario == SCENARIO_OPEN_TIMEOUT:
                self._set_phase(
                    "open_timeout_report",
                    f"保持门关闭并等待开锁后 {self.open_timeout_seconds:g} 秒的 {self._event_source_label()} 开门超时上报",
                )
                try:
                    timeout_deadline = float(unlock_event["receivedAt"]) + self.open_timeout_seconds + 1.0
                except (KeyError, TypeError, ValueError) as exc:
                    raise PhysicalScenarioError(
                        "OPEN_TIMEOUT_TIMESTAMP_MISSING",
                        f"开锁上报缺少有效接收时间，无法校验 {self.open_timeout_seconds:g} 秒时序",
                        "open_timeout_report",
                    ) from exc
                timeout_event = self._wait_alarm_type_event(
                    client,
                    alarm_type=OPEN_TIMEOUT_ALARM_TYPE,
                    error_code="OPEN_TIMEOUT_REPORT_TIMEOUT",
                    phase="open_timeout_report",
                    description="已开锁且未开门",
                    deadline=timeout_deadline,
                    timing_expectation=f"开锁后 {self.open_timeout_seconds:g}±1 秒内",
                )
                elapsed = validate_open_timeout_timing(unlock_event, timeout_event, self.open_timeout_seconds)
                self.actions.append(
                    {
                        "name": self._report_name("开门超时上报"),
                        "status": "passed",
                        "topic": timeout_event.get("topic"),
                        "payload": timeout_event.get("payload"),
                        "elapsedSinceUnlockMs": int(elapsed * 1000),
                    }
                )

                self._set_phase("door_lock", "开门超时验证完成，机械臂正在按下锁定键")
                try:
                    lock_result = self.robot.run_key_sequence(["锁定"], self.cancel_event)
                except PhysicalScenarioError as exc:
                    if exc.code == "CANCELLED":
                        raise
                    code = "OPEN_TIMEOUT_LOCK_KEY_LOAD_EXCEEDED" if exc.code == "ROBOT_LOAD_EXCEEDED" else "OPEN_TIMEOUT_LOCK_KEY_FAILED"
                    raise PhysicalScenarioError(
                        code,
                        f"已收到开门超时上报，但机械臂按锁定键失败：{exc}",
                        "door_lock",
                        peak_load=exc.peak_load,
                    ) from exc
                lock_action = {"status": "passed", **lock_result.as_dict()}
                lock_action["name"] = "开门超时后按锁定键"
                self.actions.append(lock_action)

                self._set_phase("door_lock_report", f"等待 {self._event_source_label()} 关锁上报")
                lock_close_event = self._wait_alarm_event(
                    client,
                    alarm_type=LOCK_STATE_ALARM_TYPE,
                    value=STATE_CLOSED,
                    error_code="OPEN_TIMEOUT_LOCK_REPORT_TIMEOUT",
                    phase="door_lock_report",
                    description="开门超时后机械臂点击锁定键",
                )
                self._record_report_action(self._report_name("关锁上报"), lock_close_event)
                self.status_name = "passed"
                self._set_phase(
                    "completed",
                    f"开锁后保持关门，约 {elapsed:.2f} 秒收到开门超时上报（允许误差 ±1 秒），"
                    "随后机械臂点击锁定键并确认关锁上报",
                )
                return

            self.safe_recovery_required = True
            self._set_phase("door_open", "机械臂正在执行开门轨迹并监控负载")
            try:
                open_result = self.robot.run_saved_workflow(self.open_workflow, self.cancel_event)
            except PhysicalScenarioError as exc:
                if exc.code == "ROBOT_LOAD_EXCEEDED":
                    raise PhysicalScenarioError(
                        "DOOR_OPEN_LOAD_EXCEEDED",
                        f"密码通行成功，但开门负载超限：{exc}",
                        "door_open",
                        peak_load=exc.peak_load,
                    ) from exc
                raise
            self.actions.append({"status": "passed", **open_result.as_dict()})

            self._set_phase("door_open_report", f"等待 {self._event_source_label()} 开门上报")
            door_open_event = self._wait_alarm_event(
                client,
                alarm_type=DOOR_STATE_ALARM_TYPE,
                value=STATE_OPEN,
                error_code="DOOR_OPEN_REPORT_TIMEOUT",
                phase="door_open_report",
                description="机械臂开门完成",
            )
            self._record_report_action(self._report_name("开门上报"), door_open_event)

            self._set_phase("door_close", "机械臂正在执行关门轨迹并监控负载")
            try:
                close_result = self.robot.run_saved_workflow(self.close_workflow, self.cancel_event)
            except PhysicalScenarioError as exc:
                if exc.code == "ROBOT_LOAD_EXCEEDED":
                    raise PhysicalScenarioError(
                        "DOOR_CLOSE_LOAD_EXCEEDED",
                        f"开门成功，但关门负载超限：{exc}",
                        "door_close",
                        peak_load=exc.peak_load,
                    ) from exc
                raise
            self.actions.append({"status": "passed", **close_result.as_dict()})

            self._set_phase("door_close_report", f"等待 {self._event_source_label()} 关门上报")
            door_close_event = self._wait_alarm_event(
                client,
                alarm_type=DOOR_STATE_ALARM_TYPE,
                value=STATE_CLOSED,
                error_code="DOOR_CLOSE_REPORT_TIMEOUT",
                phase="door_close_report",
                description="机械臂关门完成",
            )
            self._record_report_action(self._report_name("关门上报"), door_close_event)

            if self.scenario == SCENARIO_AUTO_LOCK:
                if self.auto_lock_enabled:
                    reference_event = door_close_event
                    reference_label = "关门上报"
                    expected_seconds = 0.5
                    tolerance_seconds = 0.5
                    timing_expectation = "关门后 1 秒内发生（另预留 1 秒 MQTT 到达时间）"
                    deadline = (
                        float(door_close_event["receivedAt"])
                        + 1.0
                        + AUTO_LOCK_MQTT_DELIVERY_GRACE_SECONDS
                    )
                    self._set_phase(
                        "auto_lock_report",
                        "不点击锁定键，等待关门后 1 秒内自动关锁，并预留 1 秒 MQTT 到达时间",
                    )
                    lock_close_event = self._wait_alarm_event(
                        client,
                        alarm_type=LOCK_STATE_ALARM_TYPE,
                        value=STATE_CLOSED,
                        error_code="AUTO_LOCK_REPORT_TIMEOUT",
                        phase="auto_lock_report",
                        description="机械臂关门完成且未点击锁定键",
                        deadline=deadline,
                        timing_expectation=timing_expectation,
                    )
                    elapsed = validate_auto_lock_timing(
                        reference_event,
                        lock_close_event,
                        expected_seconds,
                        tolerance_seconds=tolerance_seconds,
                        reference_label=reference_label,
                        expectation_label="1 秒内",
                    )
                    received_elapsed = max(
                        0.0,
                        float(lock_close_event["receivedAt"]) - float(door_close_event["receivedAt"]),
                    )
                    timing_source = (
                        "deviceEventTime"
                        if isinstance(door_close_event.get("payload"), dict)
                        and isinstance(lock_close_event.get("payload"), dict)
                        and isinstance(door_close_event["payload"].get("time"), (int, float))
                        and not isinstance(door_close_event["payload"].get("time"), bool)
                        and isinstance(lock_close_event["payload"].get("time"), (int, float))
                        and not isinstance(lock_close_event["payload"].get("time"), bool)
                        else "localReceivedAt"
                    )
                    self.actions.append(
                        {
                            "name": self._report_name("自动关锁上报"),
                            "status": "passed",
                            "topic": lock_close_event.get("topic"),
                            "payload": lock_close_event.get("payload"),
                            "autoLockEnabled": self.auto_lock_enabled,
                            "elapsedSinceDoorCloseMs": int(elapsed * 1000),
                            "receivedElapsedSinceDoorCloseMs": int(received_elapsed * 1000),
                            "timingSource": timing_source,
                        }
                    )
                    self.safe_recovery_required = False
                    self.status_name = "passed"
                    self._set_phase("completed", f"自动关锁开启：关门后约 {elapsed:.2f} 秒自动关锁并上报，全程未点击锁定键")
                    return

                try:
                    disabled_deadline = float(unlock_event["receivedAt"]) + self.open_timeout_seconds + 1.0
                except (KeyError, TypeError, ValueError) as exc:
                    raise PhysicalScenarioError(
                        "AUTO_LOCK_DISABLED_TIMESTAMP_MISSING",
                        "开锁上报缺少有效接收时间，无法验证关闭自动关锁是否生效",
                        "auto_lock_disabled_observation",
                    ) from exc
                observation_seconds = self.open_timeout_seconds + 1.0
                self._set_phase(
                    "auto_lock_disabled_observation",
                    f"观察开锁后 {observation_seconds:g} 秒内是否保持不自动关锁",
                )
                observed = self._observe_auto_lock_disabled(
                    client,
                    unlock_event=unlock_event,
                    deadline=disabled_deadline,
                )
                self.actions.append(
                    {
                        "name": f"观察开锁后 {observation_seconds:g} 秒未发生自动关锁",
                        "status": "passed",
                        "autoLockEnabled": 0,
                        "observationMs": int(observed * 1000),
                    }
                )

            self._set_phase("door_lock", "机械臂正在按下锁定键")
            try:
                lock_result = self.robot.run_key_sequence(["锁定"], self.cancel_event)
            except PhysicalScenarioError as exc:
                if exc.code == "CANCELLED":
                    raise
                code = "LOCK_KEY_LOAD_EXCEEDED" if exc.code == "ROBOT_LOAD_EXCEEDED" else "LOCK_KEY_FAILED"
                raise PhysicalScenarioError(
                    code,
                    f"关门完成，但按锁定键失败：{exc}",
                    "door_lock",
                    peak_load=exc.peak_load,
                ) from exc
            lock_action = {"status": "passed", **lock_result.as_dict()}
            lock_action["name"] = "关门后按锁定键"
            self.actions.append(lock_action)

            self._set_phase("door_lock_report", f"等待 {self._event_source_label()} 关锁上报")
            lock_close_event = self._wait_alarm_event(
                client,
                alarm_type=LOCK_STATE_ALARM_TYPE,
                value=STATE_CLOSED,
                error_code="LOCK_CLOSE_REPORT_TIMEOUT",
                phase="door_lock_report",
                description="机械臂点击锁定键",
            )
            self._record_report_action(self._report_name("关锁上报"), lock_close_event)

            self.safe_recovery_required = False
            self.status_name = "passed"
            if self.scenario == SCENARIO_AUTO_LOCK:
                self._set_phase(
                    "completed",
                    f"自动关锁关闭：开锁后 {self.open_timeout_seconds + 1:g} 秒内未自动关锁，随后机械臂点击锁定键并收到关锁上报",
                )
            else:
                self._set_phase("completed", "密码真实通行，开锁、开门、关门、关锁上报与机械臂动作全部闭环成功")
        except PhysicalScenarioError as exc:
            if self.safe_recovery_required and exc.code != "CANCELLED" and (
                client is not None or self.active_ble_session is not None
            ):
                self._run_safety_recovery(client)
            self.status_name = "cancelled" if exc.code == "CANCELLED" else "failed"
            self.phase = exc.phase
            self.error_code = exc.code
            self.error = str(exc)
            self.failure_peak_load = exc.peak_load
            recovery_message = self.safety_recovery.get("message") if self.safety_recovery.get("attempted") else ""
            self.message = f"{exc}；{recovery_message}" if recovery_message else str(exc)
        except Exception as exc:
            if self.safe_recovery_required and (client is not None or self.active_ble_session is not None):
                self._run_safety_recovery(client)
            self.status_name = "failed"
            self.error_code = "PHYSICAL_SCENARIO_ERROR"
            self.error = str(exc)
            recovery_message = self.safety_recovery.get("message") if self.safety_recovery.get("attempted") else ""
            self.message = f"{exc}；{recovery_message}" if recovery_message else str(exc)
        finally:
            if ble_session is not None:
                if borrowed_ble_session:
                    self.events.append({"type": "ble_session", "status": "retained_for_batch"})
                else:
                    try:
                        ble_session.stop()
                        self.events.append({"type": "ble_session", "status": "disconnected"})
                    except Exception as exc:
                        self.events.append({"type": "ble_session", "status": "disconnect_failed", "error": str(exc)})
            if shared_hub is not None and shared_listener_token:
                shared_hub.remove_listener(shared_listener_token)
            if owns_client and client is not None:
                try:
                    client.loop_stop()
                    client.disconnect()
                except Exception:
                    pass
            self.finished_at = time.time()

    def cancel(self) -> None:
        self.cancel_event.set()
        try:
            self.robot.stop_workflow()
        except Exception:
            pass

    def status(self) -> dict[str, Any]:
        finished = self.finished_at or time.time()
        peak_load = max(
            [self.failure_peak_load, *(float(item.get("peakLoad") or 0) for item in self.actions)],
            default=0.0,
        )
        return {
            "ok": self.status_name == "passed",
            "runId": self.run_id,
            "scenario": self.scenario,
            "status": self.status_name,
            "phase": self.phase,
            "message": self.message,
            "errorCode": self.error_code,
            "error": self.error,
            "startedAt": datetime.fromtimestamp(self.started_at).astimezone().isoformat(timespec="seconds"),
            "elapsedMs": int((finished - self.started_at) * 1000),
            "peakLoad": peak_load,
            "actions": list(self.actions),
            "events": list(self.events),
            "safetyRecovery": dict(self.safety_recovery),
        }


def import_paho_client():
    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:
        raise PhysicalScenarioError(
            "MQTT_DEPENDENCY_MISSING",
            "缺少 paho-mqtt 依赖，请先运行：pip install -r requirements.txt",
            "preflight",
        ) from exc
    return mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"mqtt-physical-{uuid.uuid4().hex[:8]}",
    )


def create_physical_ble_session(config: dict[str, Any]) -> ble_runtime.BleConnectionSession:
    session_id = str((config or {}).get("sessionId") or "")
    if session_id:
        return ble_runtime.require_ble_session(session_id)
    physical_config = {**dict(config or {}), "targetLabel": "设备 UUID"}
    resolved = ble_runtime.resolve_ble_address_from_sn(physical_config)
    return ble_runtime.BleConnectionSession(resolved)


def start_mqtt_password_door_session(request: dict[str, Any]) -> dict[str, Any]:
    return start_mqtt_physical_session({**request, "scenario": SCENARIO_PASSWORD_DOOR})


def start_mqtt_physical_session(request: dict[str, Any]) -> dict[str, Any]:
    session = MqttPasswordDoorSession(request)
    with PHYSICAL_SESSIONS_LOCK:
        PHYSICAL_SESSIONS[session.run_id] = session
        _prune_sessions_locked()
    return session.status()


def physical_session_status(request: dict[str, Any]) -> dict[str, Any]:
    run_id = str(request.get("runId") or "")
    with PHYSICAL_SESSIONS_LOCK:
        session = PHYSICAL_SESSIONS.get(run_id)
    if not session:
        return {"ok": False, "status": "missing", "error": "机械臂物理闭环会话不存在"}
    return session.status()


def stop_physical_session(request: dict[str, Any]) -> dict[str, Any]:
    run_id = str(request.get("runId") or "")
    with PHYSICAL_SESSIONS_LOCK:
        session = PHYSICAL_SESSIONS.get(run_id)
    if session:
        session.cancel()
        return session.status()
    return {"ok": True, "status": "missing"}


def _prune_sessions_locked() -> None:
    if len(PHYSICAL_SESSIONS) <= 20:
        return
    completed = [
        (run_id, session.finished_at or float("inf"))
        for run_id, session in PHYSICAL_SESSIONS.items()
        if session.status_name in TERMINAL_STATUSES
    ]
    for run_id, _finished_at in sorted(completed, key=lambda item: item[1])[: len(PHYSICAL_SESSIONS) - 20]:
        PHYSICAL_SESSIONS.pop(run_id, None)
