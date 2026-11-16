from copy import deepcopy
import pytest
from automation.configuration_runtime import configuration_request
from automation.embedded_mqtt_broker import EmbeddedBrokerManager
from automation.imported_mqtt_execution import run_case
from test_imported_case_closure import fixture


@pytest.mark.parametrize('host', ['192.168.3.12', '127.0.0.1', 'localhost'])
def test_device_address_uses_local_lan_and_selected_port(monkeypatch, host):
    monkeypatch.setattr(EmbeddedBrokerManager, 'lan_addresses', lambda: ['192.168.3.12'])
    payload = {'data': {'mqtt': {'addr': 'mqtt://wrong:1883', 'port': '{{mqttPort}}'}}}
    result = configuration_request(payload, {'expectedStatus': 'success'}, {'broker': {'host': host, 'port': 2883}})
    assert result['data']['mqtt'] == {'addr': 'mqtt://192.168.3.12:2883', 'port': 2883}
    assert payload['data']['mqtt']['addr'] == 'mqtt://wrong:1883'


@pytest.mark.parametrize('host,addresses', [('127.0.0.1', []), ('127.0.0.1', ['192.168.1.2', '10.0.0.2']), ('example.org', ['192.168.1.2'])])
def test_no_guessing_remote_or_ambiguous_host(monkeypatch, host, addresses):
    monkeypatch.setattr(EmbeddedBrokerManager, 'lan_addresses', lambda: addresses)
    with pytest.raises(ValueError):
        configuration_request({'data': {'mqtt': {'addr': 'sample'}}}, {'expectedStatus': 'success'}, {'broker': {'host': host}})


def test_negative_config_input_is_preserved_and_auth_mismatch_is_blocked():
    payload = {'data': {'mqtt': {'addr': 'invalid'}}}
    assert configuration_request(payload, {'expectedStatus': 'failure'}, {}) == payload
    with pytest.raises(ValueError, match='账号或密码'):
        configuration_request({'data': {'mqtt': {'password': ''}}}, {'expectedStatus': 'success'}, {'broker': {'password': 'fake-test-secret'}})


def config_fixture(initial=1, target=1):
    args = fixture()
    draft = args[2]['drafts'][0]
    draft['request']['data'] = {'base': {'enabled': target}}
    draft['configurationTest'] = {'path': ['base', 'enabled'], 'values': [0, 1], 'restore': True}
    state, calls = {'enabled': initial}, []
    def execute(body, message, topic):
        payload = deepcopy(message.payload)
        calls.append(payload)
        if payload['cmd'] == 'setConfig':
            state.update(payload['data']['base'])
        return {'ok': True, 'primaryReply': {'payload': {'code': '000000', 'data': {'base': deepcopy(state)}}}}
    return args, state, calls, execute


@pytest.mark.parametrize('initial,target,changes', [(1, 1, [0, 1, 1]), (0, 0, [1, 0, 0]), (1, 0, [0, 1]), (0, 1, [1, 0])])
def test_each_switch_case_proves_transition_and_restores(initial, target, changes):
    args, state, calls, execute = config_fixture(initial, target)
    result = run_case(*args, execute=execute)
    assert result['generatedVerdict']['passed']
    assert result['configurationRestoration']['passed']
    assert [c['data']['base']['enabled'] for c in calls if c['cmd'] == 'setConfig'] == changes
    assert state['enabled'] == initial
    assert len({c['serialNo'] for c in calls}) == len(calls)


def test_success_ack_with_wrong_state_fails_and_failed_restoration_stops_batch():
    args, state, calls, execute = config_fixture(1, 0)
    mutations = []
    def broken(body, message, topic):
        if message.payload['cmd'] == 'setConfig':
            mutations.append(deepcopy(message.payload))
            if len(mutations) > 1:
                return {'ok': True, 'primaryReply': {'payload': {'code': '000000'}}}
        return execute(body, message, topic)
    result = run_case(*args, execute=broken)
    assert result['protocolVerdict']['passed']
    assert not result['generatedVerdict']['passed']
    assert result['stopBatch']
    assert not result['configurationRestoration']['passed']


def test_reconnection_queries_retry_without_repeating_main_write(monkeypatch):
    monkeypatch.setattr('automation.imported_mqtt_execution.time.sleep', lambda _: None)
    args, state, calls, execute = config_fixture(0, 1)
    args[2]['drafts'][0]['configurationTest'].update(reconnect=True, restore=False)
    failures = []
    def disconnected(body, message, topic):
        if message.payload['cmd'] == 'getConfig' and state['enabled'] == 1 and len(failures) < 2:
            failures.append(1)
            return {'ok': False}
        return execute(body, message, topic)
    result = run_case(*args, execute=disconnected)
    assert result['generatedVerdict']['passed']
    assert len(failures) == 2
    assert len([c for c in calls if c['cmd'] == 'setConfig']) == 1


def test_reconnection_can_verify_state_without_fabricating_main_ack(monkeypatch):
    monkeypatch.setattr('automation.imported_mqtt_execution.time.sleep', lambda _: None)
    args, state, calls, execute = config_fixture(0, 1)
    args[2]['drafts'][0]['configurationTest'].update(reconnect=True, restore=False)
    def no_ack(body, message, topic):
        result = execute(body, message, topic)
        return {'ok': False} if message.payload['cmd'] == 'setConfig' else result
    result = run_case(*args, execute=no_ack)
    assert not result['protocolVerdict']['passed']
    assert result['functionalVerification']['verdict']['passed']
    assert not result.get('stopBatch')


def test_missing_reviewed_query_blocks_configuration_without_writing():
    args, _, _, _ = config_fixture()
    args[2]['drafts'][1].pop('review')
    with pytest.raises(ValueError, match='未发送'):
        run_case(*args, execute=lambda *args: pytest.fail('must not send configuration'))


@pytest.mark.parametrize('initial,target', [(2, 1), (0, 2)])
def test_undeclared_original_or_target_blocks_before_mutation(initial, target):
    args, state, calls, execute = config_fixture(initial, target)
    result = run_case(*args, execute=execute)
    assert not result['generatedVerdict']['passed']
    assert not any(call['cmd'] == 'setConfig' for call in calls)
    assert state['enabled'] == initial
