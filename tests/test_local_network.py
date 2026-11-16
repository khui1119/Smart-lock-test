from copy import deepcopy
from types import SimpleNamespace

import pytest

from automation import local_network
from automation.configuration_runtime import configuration_request
from automation.imported_mqtt_execution import run_case
from test_imported_case_closure import fixture


NETWORK = {'ip': '192.168.110.50', 'mask': '255.255.255.0', 'gateway': '192.168.110.1', 'dns': '192.168.110.1'}


def test_edited_dynamic_request_is_rejected_before_probing():
    with pytest.raises(ValueError, match='字段已被修改'):
        configuration_request({'data': []}, {'expectedStatus': 'success', 'configurationTest': {'runtimeNetwork': True}},
                              {}, network_provider=lambda host: pytest.fail('must validate before probe'))


def test_probe_excludes_known_hosts_and_reads_adapter_each_time(monkeypatch):
    reads, probes = [], []
    def snapshot():
        reads.append(1)
        return [{'ip': '192.168.110.162', 'prefix': 24, 'gateway': '192.168.110.1',
                 'dns': ['192.168.110.1'], 'occupied': ['192.168.110.2']}]
    monkeypatch.setattr(local_network, 'adapter_snapshot', snapshot)
    monkeypatch.setattr(local_network.random, 'SystemRandom', lambda: SimpleNamespace(sample=lambda *args: [1, 162, 2, 3, 50]))
    def occupied(ip, source):
        probes.append(ip)
        return ip.endswith('.3')
    monkeypatch.setattr(local_network, 'address_in_use', occupied)
    assert local_network.static_network_settings() == NETWORK
    assert local_network.static_network_settings() == NETWORK
    assert len(reads) == 2
    assert probes == ['192.168.110.3', '192.168.110.50'] * 2


def test_ambiguous_network_does_not_probe(monkeypatch):
    monkeypatch.setattr(local_network, 'adapter_snapshot', lambda: [{'ip': '10.0.0.1'}, {'ip': '192.168.1.1'}])
    with pytest.raises(ValueError, match='多个'):
        local_network.static_network_settings()


@pytest.mark.parametrize('status,expected', [(0, True), (67, False), (87, None)])
def test_ping_timeout_still_checks_arp_and_probe_errors_fail_closed(monkeypatch, status, expected):
    monkeypatch.setattr(local_network.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=1))
    monkeypatch.setattr(local_network.ctypes, 'windll', SimpleNamespace(iphlpapi=SimpleNamespace(SendARP=lambda *a: status)), raising=False)
    if expected is None:
        with pytest.raises(ValueError, match='ARP'):
            local_network.address_in_use('192.168.110.50', '192.168.110.162')
    else:
        assert local_network.address_in_use('192.168.110.50', '192.168.110.162') is expected


@pytest.mark.parametrize('dhcp', [1, 2])
def test_static_network_reads_back_and_restores_original_mode(dhcp):
    args = fixture()
    main, query = args[2]['drafts']
    query['request']['data'] = 'net'
    main['configurationTest'] = {'path': ['net'], 'runtimeNetwork': True, 'restore': True, 'reconnect': True}
    main['request']['data'] = {'net': {'dhcp': 1, **{k: '{{localNetwork.' + k + '}}' for k in NETWORK}}}
    original = {'dhcp': dhcp, **{**NETWORK, 'ip': '192.168.110.60'}} if dhcp == 1 else {'dhcp': 2}
    state, writes = deepcopy(original), []
    def execute(body, message, topic):
        if message.payload['cmd'] == 'setConfig':
            writes.append(deepcopy(message.payload['data']['net']))
            state.clear()
            state.update(message.payload['data']['net'])
        return {'ok': True, 'primaryReply': {'payload': {'code': '000000', 'data': {'net': deepcopy(state)}}}}
    result = run_case(*args, execute=execute, network_provider=lambda host: NETWORK)
    assert result['generatedVerdict']['passed']
    assert result['configurationRestoration']['passed']
    assert result['published']['payload']['data']['net'] == {'dhcp': 1, **NETWORK}
    assert writes == [{'dhcp': 1, **NETWORK}, original]
    assert state == original


def test_cloud_uses_bound_executor_provider_not_server_adapter(monkeypatch):
    from automation.cloud_hub import HubHandler
    from automation import mqtt_service
    from automation.device_profiles import DeviceProfileCatalog
    handler = object.__new__(HubHandler)
    handler.headers = {'X-Smartlock-Binding': 'user:agent:boot'}
    dispatched = []
    def dispatch(*args):
        dispatched.append(args)
        return {'status': 200, 'body': {'ok': True, 'network': NETWORK}}
    handler.server = SimpleNamespace(hub=SimpleNamespace(dispatch=dispatch, content=SimpleNamespace(
        get=lambda *a: {}, profiles=lambda: {})))
    monkeypatch.setattr(DeviceProfileCatalog, 'from_document', lambda *a, **k: None)
    monkeypatch.setattr(local_network, 'adapter_snapshot', lambda: pytest.fail('must not read server NIC'))
    def build(*args, **kwargs):
        data = kwargs['network_provider']('cloud-broker')
        return SimpleNamespace(topic='test', payload=data, json=lambda: '{}')
    monkeypatch.setattr(mqtt_service, 'build_published_message', build)
    result = handler.cloud_mqtt_api(7, '/api/build', {})
    assert result['payload'] == NETWORK
    assert dispatched == [(7, 'user:agent:boot', 'POST', '/api/network/static-config', {'host': 'cloud-broker'})]
