import base64
import threading
import time
from pathlib import Path

import pytest

from automation.cloud_hub import Hub, HubError
from automation.cloud_protocol import VERSION


def enrolled(tmp_path, name):
    # Leave enough room for encrypted snapshot persistence on slower CI/Windows filesystems.
    hub = Hub(tmp_path, request_timeout=0.8, offline_after=0.5)
    hub.add_user(name, "password-123")
    session = hub.login(name, "password-123")
    code = hub.pairing(hub.user_for_session(session))
    agent = hub.enroll(code, name + "-pc", VERSION)
    return hub, session, agent


def test_account_password_has_no_minimum_length_but_cannot_be_empty(tmp_path):
    hub = Hub(tmp_path)
    hub.add_user("short", "1")
    assert hub.user_for_session(hub.login("short", "1")) == 1
    with pytest.raises(HubError, match="密码不能为空"):
        hub.add_user("empty", "")


def test_two_users_have_separate_agents_and_bindings(tmp_path):
    hub = Hub(tmp_path)
    hub.add_user("alice", "password-123")
    hub.add_user("bob", "password-456")
    a = hub.login("alice", "password-123")
    b = hub.login("bob", "password-456")
    aa = hub.enroll(hub.pairing(hub.user_for_session(a)), "alice-pc", VERSION)
    bb = hub.enroll(hub.pairing(hub.user_for_session(b)), "bob-pc", VERSION)
    assert aa["token"] != bb["token"] and aa["agentId"] != bb["agentId"]
    assert hub.status(hub.user_for_session(a))["scope"] != hub.status(hub.user_for_session(b))["scope"]


def test_pairing_is_single_use_and_expires(tmp_path):
    hub = Hub(tmp_path)
    hub.add_user("alice", "password-123")
    user = hub.user_for_session(hub.login("alice", "password-123"))
    code = hub.pairing(user)
    hub.enroll(code, "pc", VERSION)
    with pytest.raises(HubError):
        hub.enroll(code, "pc2", VERSION)
    code = hub.pairing(user)
    hub.pairings[next(iter(hub.pairings))] = (user, time.time() - 1)
    with pytest.raises(HubError):
        hub.enroll(code, "pc3", VERSION)


def test_old_binding_is_rejected_after_repair(tmp_path):
    hub, session, agent = enrolled(tmp_path, "alice")
    user = hub.user_for_session(session)
    boot = "a" * 32
    hub.online[agent["agentId"]] = (boot, time.time())
    binding = hub.status(user)["binding"]
    with pytest.raises(HubError):
        hub.dispatch(user, binding + "x", "GET", "/api/config", {})


def test_poll_delivers_job_once_and_duplicate_result_is_rejected(tmp_path):
    hub, session, agent = enrolled(tmp_path, "alice")
    user = hub.user_for_session(session)
    boot = "b" * 32
    hub.online[agent["agentId"]] = (boot, time.time())
    binding = hub.status(user)["binding"]
    result = {}

    def submit():
        try:
            result["value"] = hub.dispatch(user, binding, "GET", "/api/config", {})
        except HubError as exc:
            result["error"] = exc

    thread = threading.Thread(target=submit)
    thread.start()
    for _ in range(30):
        with hub.cv:
            job = next(iter(hub.jobs.values()), None)
            if job:
                break
        time.sleep(0.005)
    first = hub.poll(agent["token"], boot, capacity=1, wait=0)
    second = hub.poll(agent["token"], boot, capacity=1, wait=0)
    assert first["job"] and second["job"] is None
    hub.complete(agent["token"], boot, first["job"]["id"], {"status": 200, "body": {"ok": True}}, [])
    with pytest.raises(HubError):
        hub.complete(agent["token"], boot, first["job"]["id"], {"status": 200, "body": {"ok": True}}, [])
    thread.join(1)
    assert result["value"]["body"]["ok"] is True


def test_delivered_disconnect_is_unknown_and_not_replayed(tmp_path):
    hub, session, agent = enrolled(tmp_path, "alice")
    user = hub.user_for_session(session)
    boot = "c" * 32
    hub.online[agent["agentId"]] = (boot, time.time())
    binding = hub.status(user)["binding"]
    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("error", _dispatch(hub, user, binding)))
    thread.start()
    for _ in range(30):
        with hub.cv:
            job = next(iter(hub.jobs.values()), None)
            if job:
                break
        time.sleep(0.005)
    delivered = hub.poll(agent["token"], boot, wait=0)["job"]
    hub.online[agent["agentId"]] = (boot, time.time() - 1)
    thread.join(1)
    assert isinstance(result["error"], HubError) and hub.jobs[delivered["id"]].state == "unknown"
    assert hub.poll(agent["token"], boot, wait=0)["job"] is None


def _dispatch(hub, user, binding):
    try:
        hub.dispatch(user, binding, "GET", "/api/config", {})
    except HubError as exc:
        return exc


def test_not_sent_disconnect_is_removed(tmp_path):
    hub, session, agent = enrolled(tmp_path, "alice")
    user = hub.user_for_session(session)
    boot = "d" * 32
    hub.online[agent["agentId"]] = (boot, time.time())
    binding = hub.status(user)["binding"]
    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("error", _dispatch(hub, user, binding)))
    thread.start()
    for _ in range(30):
        if hub.jobs:
            break
        time.sleep(0.005)
    hub.online[agent["agentId"]] = (boot, time.time() - 1)
    thread.join(1)
    assert result["error"].status == 504 and not hub.jobs


def test_report_isolated_and_traversal_rejected(tmp_path):
    hub, session, agent = enrolled(tmp_path, "alice")
    user = hub.user_for_session(session)
    with pytest.raises(HubError):
        hub.complete(agent["token"], "e" * 32, "x" * 32, {"status": 200, "body": {}},
                     [{"name": "x" * 32 + "/../bob/x.html", "data": base64.b64encode(b"x").decode()}])
    assert not (tmp_path / "reports" / "bob").exists()


def test_restart_marks_inflight_history_unknown(tmp_path):
    hub, session, agent = enrolled(tmp_path, "alice")
    user = hub.user_for_session(session)
    boot = "f" * 32
    hub.online[agent["agentId"]] = (boot, time.time())
    binding = hub.status(user)["binding"]
    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("error", _dispatch(hub, user, binding)))
    thread.start()
    for _ in range(30):
        if hub.jobs:
            break
        time.sleep(0.005)
    hub.poll(agent["token"], boot, wait=0)
    hub.online[agent["agentId"]] = (boot, time.time() - 1)
    thread.join(1)
    restarted = Hub(tmp_path)
    assert restarted.history(user)[0]["state"] == "unknown"
