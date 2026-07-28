from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen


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
