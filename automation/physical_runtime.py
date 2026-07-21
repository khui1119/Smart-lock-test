from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

import mqtt_protocol as protocol


PHYSICAL_SESSIONS: dict[str, "MqttPasswordDoorSession"] = {}
PHYSICAL_SESSIONS_LOCK = threading.Lock()
TERMINAL_STATUSES = {"passed", "failed", "cancelled"}
DOOR_STATE_ALARM_TYPE = 0
LOCK_STATE_ALARM_TYPE = 1
STATE_CLOSED = "0"
STATE_OPEN = "1"


class PhysicalScenarioError(RuntimeError):
    def __init__(self, code: str, message: str, phase: str, *, peak_load: float = 0.0) -> None:
        super().__init__(message)
        self.code = code
        self.phase = phase
        self.peak_load = peak_load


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


class MqttPasswordDoorSession:
    def __init__(
        self,
        request: dict[str, Any],
        *,
        mqtt_factory: Callable[[], Any] | None = None,
        robot: Any | None = None,
        auto_start: bool = True,
    ) -> None:
        self.run_id = uuid.uuid4().hex[:16]
        self.request = request
        self.device_uuid = str(request.get("uuid") or "").strip()
        self.password = str(request.get("password") or "").strip()
        self.open_workflow = str((request.get("robot") or {}).get("openWorkflow") or "开门轨迹").strip()
        self.close_workflow = str((request.get("robot") or {}).get("closeWorkflow") or "关门轨迹").strip()
        self.event_timeout = max(1.0, min(180.0, float(request.get("eventTimeout") or 30)))
        self.cancel_event = threading.Event()
        self.subscribed = threading.Event()
        self.messages: queue.Queue[dict[str, Any]] = queue.Queue()
        self.events: list[dict[str, Any]] = []
        self.actions: list[dict[str, Any]] = []
        self.status_name = "pending"
        self.phase = "pending"
        self.message = "等待启动"
        self.error_code = ""
        self.error = ""
        self.failure_peak_load = 0.0
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.mqtt_factory = mqtt_factory or import_paho_client
        self.robot = robot or RobotHttpClient(request.get("robot") or {})
        self.thread = threading.Thread(target=self.run, daemon=True, name=f"mqtt-physical-{self.run_id}")
        self._validate_request()
        if auto_start:
            self.thread.start()

    def _validate_request(self) -> None:
        protocol.require_uuid(self.device_uuid)
        if not self.password or not self.password.isdigit():
            raise PhysicalScenarioError(
                "PASSWORD_UNSUPPORTED",
                "首条机械臂闭环用例仅支持数字密码",
                "preflight",
            )
        if len(self.password) != 6:
            raise PhysicalScenarioError("PASSWORD_LENGTH_INVALID", "机械臂闭环密码必须是 6 位数字", "preflight")
        broker = self.request.get("broker") or {}
        if not str(broker.get("host") or "").strip():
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

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties=None) -> None:
        failed = any(getattr(code, "is_failure", False) for code in (reason_codes or []))
        self.events.append({"type": "subscribe", "mid": mid, "failed": failed})
        if failed:
            return
        self.subscribed.set()

    def _on_message(self, client, userdata, mqtt_message) -> None:
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        self.messages.put({"topic": mqtt_message.topic, "payload": payload, "raw": raw})

    def _access_matches(self, item: dict[str, Any]) -> bool:
        payload = item.get("payload")
        if item.get("topic") != protocol.EVENT_TOPIC or not isinstance(payload, dict):
            return False
        data = payload.get("data")
        return (
            payload.get("uuid") == self.device_uuid
            and payload.get("cmd") == "access"
            and isinstance(data, dict)
            and data.get("type") == 0
            and data.get("result") == 0
            and str(data.get("code") or "") == self.password
        )

    def _alarm_matches(self, item: dict[str, Any], alarm_type: int, value: str) -> bool:
        payload = item.get("payload")
        if item.get("topic") != protocol.EVENT_TOPIC or not isinstance(payload, dict):
            return False
        data = payload.get("data")
        return (
            payload.get("uuid") == self.device_uuid
            and payload.get("cmd") == "alarm"
            and isinstance(data, dict)
            and data.get("type") == alarm_type
            and str(data.get("value", "")) == value
        )

    def _next_event(self, deadline: float) -> dict[str, Any] | None:
        while time.time() < deadline:
            if self.cancel_event.is_set():
                raise PhysicalScenarioError("CANCELLED", "用户终止了机械臂物理闭环", "cancelled")
            try:
                item = self.messages.get(timeout=min(0.2, max(0.01, deadline - time.time())))
            except queue.Empty:
                continue
            self.events.append({"type": "message", "topic": item.get("topic"), "payload": item.get("payload")})
            return item
        return None

    def _ack_event(self, client: Any, item: dict[str, Any]) -> None:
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

    def _wait_password_success_events(self, client: Any) -> list[tuple[str, dict[str, Any]]]:
        deadline = time.time() + self.event_timeout
        matched: dict[str, dict[str, Any]] = {}
        ordered: list[tuple[str, dict[str, Any]]] = []
        while time.time() < deadline and len(matched) < 2:
            item = self._next_event(deadline)
            if item is None:
                break
            key = "access" if self._access_matches(item) else (
                "unlock" if self._alarm_matches(item, LOCK_STATE_ALARM_TYPE, STATE_OPEN) else ""
            )
            if not key:
                continue
            self._ack_event(client, item)
            if key not in matched:
                matched[key] = item
                ordered.append((key, item))
        if "access" not in matched:
            raise PhysicalScenarioError(
                "ACCESS_REPORT_TIMEOUT",
                f"机械臂输入密码后 {self.event_timeout:g} 秒内未收到匹配的密码通行成功上报",
                "password_reports",
            )
        if "unlock" not in matched:
            raise PhysicalScenarioError(
                "LOCK_OPEN_REPORT_TIMEOUT",
                f"密码通行成功后 {self.event_timeout:g} 秒内未收到开锁上报 alarm(type=1,value=1)",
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
    ) -> dict[str, Any]:
        deadline = time.time() + self.event_timeout
        while time.time() < deadline:
            item = self._next_event(deadline)
            if item is None:
                break
            if not self._alarm_matches(item, alarm_type, value):
                continue
            self._ack_event(client, item)
            return item
        raise PhysicalScenarioError(
            error_code,
            f"{description}后 {self.event_timeout:g} 秒内未收到对应上报 alarm(type={alarm_type},value={value})",
            phase,
        )

    def _record_report_action(self, name: str, event: dict[str, Any]) -> None:
        self.actions.append(
            {
                "name": name,
                "status": "passed",
                "topic": event.get("topic"),
                "payload": event.get("payload"),
            }
        )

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
        try:
            self.status_name = "running"
            password_keys = list(self.password) + ["OK"]
            required_keys = password_keys + ["锁定"]
            self._set_phase("preflight", "检查机械臂连接、标定和开关门流程")
            preflight = self.robot.preflight(required_keys, [self.open_workflow, self.close_workflow])
            self.actions.append(
                {
                    "name": "机械臂预检",
                    "status": "passed",
                    "loadLimit": (preflight.get("motion") or {}).get("load_limit"),
                }
            )

            self._set_phase("mqtt_subscribe", "订阅 MQTT 通行、开锁、开门、关门和关锁上报")
            broker = self.request.get("broker") or {}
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

            self._set_phase("password_input", "机械臂正在动态输入密码并点击 OK")
            password_result = self.robot.run_key_sequence(password_keys, self.cancel_event)
            self.actions.append({"status": "passed", **password_result.as_dict()})

            self._set_phase("password_reports", "等待 MQTT 密码通行成功和开锁上报")
            password_reports = self._wait_password_success_events(client)
            for report_type, event in password_reports:
                self._record_report_action(
                    "MQTT 密码通行上报" if report_type == "access" else "MQTT 开锁上报",
                    event,
                )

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
                        f"开门成功，但关门负载超限：{exc}",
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

            self._set_phase("door_lock_report", "等待 MQTT 关锁上报")
            lock_close_event = self._wait_alarm_event(
                client,
                alarm_type=LOCK_STATE_ALARM_TYPE,
                value=STATE_CLOSED,
                error_code="LOCK_CLOSE_REPORT_TIMEOUT",
                phase="door_lock_report",
                description="机械臂点击锁定键",
            )
            self._record_report_action("MQTT 关锁上报", lock_close_event)

            self.status_name = "passed"
            self._set_phase("completed", "密码真实通行，开锁、开门、关门、关锁上报与机械臂动作全部闭环成功")
        except PhysicalScenarioError as exc:
            self.status_name = "cancelled" if exc.code == "CANCELLED" else "failed"
            self.phase = exc.phase
            self.error_code = exc.code
            self.error = str(exc)
            self.failure_peak_load = exc.peak_load
            self.message = str(exc)
        except Exception as exc:
            self.status_name = "failed"
            self.error_code = "PHYSICAL_SCENARIO_ERROR"
            self.error = str(exc)
            self.message = str(exc)
        finally:
            if client is not None:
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


def start_mqtt_password_door_session(request: dict[str, Any]) -> dict[str, Any]:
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
