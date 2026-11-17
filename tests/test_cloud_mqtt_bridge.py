from copy import deepcopy
import json
import threading
import time
import os
import socket
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from automation import mqtt_runtime, mqtt_service
from automation.cloud_hub import Hub, HubHandler, HubError
from automation.cloud_protocol import VERSION, BRIDGE_MQTT_PATH
from automation.mqtt_bridge_transport import bridge_transport, stop_bridge_transports
from test_imported_case_closure import fixture as config_context
from test_imported_mqtt_events import event_context, message as event_message
from test_cloud_transport import cloud, browser, call, login


class FakeBroker:
    CallbackAPIVersion = SimpleNamespace(VERSION2=2)

    def __init__(self):
        self.clients = []
        self.sent = []
        self.config = {'base': {'volume': 2}}

    def Client(self, version, client_id):
        broker = self
        class Client:
            def username_pw_set(self, *args):
                pass
            def connect(self, *args, **kwargs):
                pass
            def loop_start(self):
                self.on_connect(self, None, None, 0)
            def loop_stop(self):
                pass
            def disconnect(self):
                pass
            def subscribe(self, *args, **kwargs):
                # Native session explicitly supports synchronous test subscriptions.
                return None
            def publish(self, topic, payload, **kwargs):
                data = json.loads(payload)
                broker.sent.append((topic, data, kwargs))
                if data.get('cmd') in ('getConfig', 'setConfig'):
                    if data['cmd'] == 'setConfig':
                        broker.config.update(deepcopy(data['data']))
                    reply = {'uuid': data['uuid'], 'serialNo': data['serialNo'], 'cmd': data['cmd'], 'code': '000000',
                             'data': deepcopy(broker.config)}
                    self.on_message(self, None, SimpleNamespace(topic='v2/current-device/reply',
                        payload=json.dumps(reply).encode(), retain=False))
                return SimpleNamespace(rc=0, wait_for_publish=lambda **kwargs: None)
        client = Client()
        self.clients.append(client)
        return client


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    broker = FakeBroker()
    monkeypatch.setattr(mqtt_service, 'import_paho', lambda: broker)
    hub = Hub(tmp_path, request_timeout=3)
    hub.add_user('bridge-user', 'synthetic-password')
    user = hub.user_for_session(hub.login('bridge-user', 'synthetic-password'))
    agent = hub.enroll(hub.pairing(user), 'Synthetic PC', VERSION)
    boot = 'a' * 32
    hub.online[agent['agentId']] = (boot, time.time())
    handler = object.__new__(HubHandler)
    handler.server = SimpleNamespace(hub=hub)
    handler.headers = {'X-Smartlock-Mqtt-Location': 'bridge', 'X-Smartlock-Binding': hub.status(user)['binding']}
    jobs = []
    stop = threading.Event()
    def work():
        while not stop.is_set():
            try:
                result = hub.poll(agent['token'], boot, 1, wait=0.01)
            except HubError:
                return
            job = result.get('job')
            if not job:
                continue
            jobs.append(job)
            assert job['path'] == BRIDGE_MQTT_PATH
            assert job['cloudContext'] is None
            try:
                result = {'status': 200, 'body': bridge_transport(job['body'])}
            except Exception as exc:
                result = {'status': 400, 'body': {'ok': False, 'error': str(exc)}}
            hub.complete(agent['token'], boot, job['id'], result, [])
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    yield hub, handler, user, broker, jobs
    # Close public wrappers first while their executor is still available.
    for session_id, owner in list(hub.mqtt_sessions.items()):
        mqtt_runtime.stop_mqtt_batch_session({'sessionId': session_id})
    for session_id, owner in list(hub.listen_sessions.items()):
        mqtt_service.stop_listen_session({'sessionId': session_id})
    stop.set()
    thread.join(2)
    stop_bridge_transports()
    hub.db.close()


def install_context(hub, user, document, drafts):
    drafts = deepcopy(drafts)
    drafts.update(schemaVersion=1, revision=1)
    for row in drafts['drafts']:
        row.setdefault('review', {}).update(status='confirmed', reviewer='test', reviewedAt='2026-11-17T00:00:00Z')
    hub.content.put(0, 'protocol-catalog', document)
    hub.content.put(user, 'generated-case-drafts', drafts)


@pytest.mark.parametrize('original', [2, 7])
def test_imported_configuration_keeps_cloud_gates_and_runs_full_closure_on_bridge(bridge, original):
    hub, handler, user, broker, jobs = bridge
    request, document, drafts, _ = config_context()
    broker.config['base']['volume'] = original
    drafts['drafts'][0]['configurationTest'] = {'path': ['base', 'volume'], 'values': [2, 7], 'restore': True}
    install_context(hub, user, document, drafts)
    result = handler.cloud_mqtt_api(user, '/api/run', request)
    assert result['generatedVerdict']['passed'], result
    assert result['configurationRestoration']['passed']
    assert result['executionLocation'] == 'bridge'
    expected = ['getConfig', 'setConfig', 'getConfig', 'setConfig', 'getConfig']
    if original == 7:
        expected[1:1] = ['setConfig', 'getConfig']
    assert [payload['cmd'] for _, payload, _ in broker.sent] == expected
    assert broker.config == {'base': {'volume': original}}
    assert not hub.mqtt_sessions
    assert hub.db.execute("SELECT name FROM cloud_documents WHERE name LIKE 'request-%'").fetchall() == []
    assert hub.history(user) == []
    assert jobs[0]['body']['action'] == 'batch/start'
    assert jobs[-1]['body']['action'] == 'batch/stop'


def test_unreviewed_case_does_not_publish_even_through_bridge(bridge):
    hub, handler, user, broker, _ = bridge
    request, document, drafts, _ = config_context()
    install_context(hub, user, document, drafts)
    saved = hub.content.get(user, 'generated-case-drafts')
    saved['drafts'][0].pop('review')
    hub.content.put(user, 'generated-case-drafts', saved)
    with pytest.raises(HubError, match='审核'):
        handler.cloud_mqtt_api(user, '/api/run', request)
    assert broker.sent == []
    assert not hub.mqtt_sessions


def test_mqtt_configuration_uses_bound_computers_addresses_during_cloud_build(bridge, monkeypatch):
    from automation.embedded_mqtt_broker import EmbeddedBrokerManager
    hub, handler, user, broker, jobs = bridge
    request, document, drafts, _ = config_context()
    drafts['drafts'][0]['request']['data'] = {'mqtt': {'addr': 'document-placeholder'}}
    request['broker'] = {'host': '127.0.0.1', 'port': 2883}
    callers = []
    def addresses():
        callers.append(threading.current_thread())
        return ['192.0.2.5']
    monkeypatch.setattr(EmbeddedBrokerManager, 'lan_addresses', addresses)
    install_context(hub, user, document, drafts)
    result = handler.cloud_mqtt_api(user, '/api/build', request)
    assert result['payload']['data']['mqtt']['addr'] == 'mqtt://192.0.2.5:2883'
    assert all(thread is not threading.current_thread() for thread in callers)
    assert [job['body']['action'] for job in jobs] == ['mqtt/addresses']
    assert broker.clients == []


def test_batch_reuse_owner_checks_and_execution_location_pinning(bridge):
    hub, handler, user, broker, jobs = bridge
    result = handler.cloud_mqtt_api(user, '/api/mqtt/session/start', {'broker': {'host': 'synthetic'}})
    public_id = result['sessionId']
    assert result['executionLocation'] == 'bridge'
    assert public_id != mqtt_runtime.MQTT_BATCH_SESSIONS[public_id].local_id
    handler.headers['X-Smartlock-Mqtt-Location'] = 'cloud'
    with pytest.raises(HubError, match='执行位置'):
        handler.cloud_mqtt_api(user, '/api/run', {'mqttSessionId': public_id})
    with pytest.raises(HubError, match='不属于'):
        handler.cloud_mqtt_api(user + 1, '/api/run', {'mqttSessionId': public_id})
    handler.cloud_mqtt_api(user, '/api/mqtt/session/stop', {'sessionId': public_id})
    assert not hub.mqtt_sessions
    assert len(broker.clients) == 1
    assert broker.sent == []


def test_bound_executor_change_and_offline_do_not_fall_back_to_cloud(bridge):
    hub, handler, user, broker, _ = bridge
    handler.headers['X-Smartlock-Binding'] = 'stale-binding'
    with pytest.raises(HubError, match='执行端已变更'):
        handler.cloud_mqtt_api(user, '/api/mqtt/session/start', {'broker': {'host': 'synthetic'}})
    hub.online.clear()
    # Stop polling first so the synthetic executor cannot immediately come online again.
    with hub.cv:
        hub.db.execute('DELETE FROM agents WHERE user=?', (user,))
        hub.db.commit()
    with pytest.raises(HubError, match='设备桥未连接'):
        handler.cloud_mqtt_api(user, '/api/mqtt/session/start', {'broker': {'host': 'synthetic'}})
    assert not broker.clients


def test_imported_events_are_checked_and_acknowledged_on_cloud_before_local_publish(bridge):
    hub, handler, user, broker, _ = bridge
    request, document, drafts, _ = event_context()
    install_context(hub, user, document, drafts)
    started = handler.cloud_mqtt_api(user, '/api/listen/start', request)
    client = broker.clients[-1]
    event = event_message()
    client.on_message(client, None, SimpleNamespace(topic=event['topic'], payload=json.dumps(event['payload']).encode(), retain=False))
    result = handler.cloud_mqtt_api(user, '/api/listen/poll', {'sessionId': started['sessionId']})
    assert result['received'][0]['eventVerdict']['passed']
    assert broker.sent[-1][0] == 'event/current-device/reply'
    assert broker.sent[-1][1]['serialNo'] == 'received-123'
    assert broker.sent[-1][2]['retain'] is False
    before = len(broker.sent)
    document['revision'] += 1
    hub.content.put(0, 'protocol-catalog', document)
    event['payload']['serialNo'] = 'after-change'
    client.on_message(client, None, SimpleNamespace(topic=event['topic'], payload=json.dumps(event['payload']).encode(), retain=False))
    result = handler.cloud_mqtt_api(user, '/api/listen/poll', {'sessionId': started['sessionId']})
    assert not result['received'][0]['eventVerdict']['passed']
    assert len(broker.sent) == before
    handler.cloud_mqtt_api(user, '/api/listen/stop', {'sessionId': started['sessionId']})


def test_browser_cannot_call_transport_endpoint_directly(cloud):
    _, url = cloud
    client = browser()
    login(client, url)
    code, raw, _ = call(client, url + BRIDGE_MQTT_PATH, {'action': 'batch/start', 'request': {'broker': {'host': 'synthetic'}}})
    assert code == 403
    assert '内部调用' in json.loads(raw)['error']


def test_invalid_execution_location_is_rejected_before_connect(cloud):
    _, url = cloud
    client = browser()
    login(client, url)
    code, raw, _ = call(client, url + '/api/mqtt/session/start', {'broker': {'host': 'synthetic'}},
                         {'X-Smartlock-Mqtt-Location': 'invalid'})
    assert code == 400
    assert '请选择' in json.loads(raw)['error']


def test_executor_transport_uses_authenticated_loopback_and_no_profile_cache(tmp_path, monkeypatch):
    import mqtt_visual_runner as runner
    import windows_executor as executor
    broker = FakeBroker()
    monkeypatch.setattr(mqtt_service, 'import_paho', lambda: broker)
    server = runner.ServiceHttpServer(('127.0.0.1', 0), runner.Handler)
    server.executor_token = 'synthetic-token'
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    try:
        status, _ = executor.request_json(url + BRIDGE_MQTT_PATH)
        assert status == 403
        job = {'id': 'b' * 32, 'method': 'POST', 'path': BRIDGE_MQTT_PATH,
               'body': {'action': 'batch/start', 'request': {'broker': {'host': 'synthetic'}}}, 'cloudContext': None}
        result = executor.execute_job(job, url, server.executor_token, tmp_path)
        assert result['result']['status'] == 200
        assert result['result']['body']['status'] == 'ready'
        assert not list(tmp_path.iterdir())
    finally:
        stop_bridge_transports()
        server.shutdown()
        server.server_close()
        thread.join(2)


def test_private_loopback_broker_returns_a_correlated_reply_through_bridge(bridge, monkeypatch, tmp_path):
    executable = Path(__file__).resolve().parents[1] / 'runtime/mosquitto/mosquitto.exe'
    if os.name != 'nt' or not executable.is_file():
        pytest.skip('bundled Windows loopback broker unavailable')
    import paho.mqtt.client as mqtt
    hub, handler, user, _, jobs = bridge
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    config = tmp_path / 'broker.conf'
    config.write_text(f'listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n', encoding='utf-8')
    process = subprocess.Popen([str(executable), '-c', str(config)], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    device = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='synthetic-device-' + str(port))
    ready = threading.Event()
    sent = []
    def on_connect(client, userdata, flags, reason, properties=None):
        client.subscribe('v2/current-device/request', qos=1)
    def on_subscribe(client, userdata, mid, reasons, properties=None):
        ready.set()
    def on_message(client, userdata, message):
        request = json.loads(message.payload)
        sent.append(request)
        client.publish('v2/current-device/reply', json.dumps({'cmd': request['cmd'], 'uuid': request['uuid'],
            'serialNo': request['serialNo'], 'code': '000000', 'data': {'base': {'volume': 2}}}), qos=1)
    device.on_connect, device.on_subscribe, device.on_message = on_connect, on_subscribe, on_message
    try:
        deadline = time.monotonic() + 5
        while True:
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                    break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    pytest.fail('private synthetic broker did not start')
                time.sleep(0.05)
        device.connect('127.0.0.1', port)
        device.loop_start()
        assert ready.wait(3)
        monkeypatch.setattr(mqtt_service, 'import_paho', lambda: mqtt)
        request, document, drafts, _ = config_context()
        request.update(caseId=drafts['drafts'][1]['caseId'], broker={'host': '127.0.0.1', 'port': port}, timeout=2)
        install_context(hub, user, document, drafts)
        result = handler.cloud_mqtt_api(user, '/api/run', request)
        assert result['generatedVerdict']['passed'], result
        assert result['executionLocation'] == 'bridge'
        assert len(sent) == 1
        assert sent[0]['cmd'] == 'getConfig'
        assert any(job['body']['action'] == 'batch/run' for job in jobs)
    finally:
        device.disconnect()
        device.loop_stop()
        process.terminate()
        process.wait(timeout=5)
