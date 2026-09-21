from copy import deepcopy

import pytest
import mqtt_protocol
import ble_protocol
from automation import consistency_runtime as runtime
from automation.ble_runtime import ble_preset_for_request
from automation.consistency_protocol import permission_ble_data, permission_entries
from automation.case_definitions import COMMAND_PRESETS


class Device:
    def __init__(self):
        self.permissions = {}
        self.config = {2: 1, 3: 1, 4: 1, 5: 1, 6: 1780000000, 21: 20}
        self.calls = []

    def ble(self, case_id, **kwargs):
        request = {'modelId': '002'}
        for key, value in kwargs.items():
            request[{'open_timeout_seconds': 'openTimeoutSeconds', 'permission_code': 'permissionCode', 'permission_data': 'permissionData', 'system_time': 'systemTime'}[key]] = value
        preset = ble_preset_for_request(case_id, request)
        assert preset, f'No executable preset: {case_id}'
        self.calls.append(('ble', case_id, deepcopy(request)))
        command = preset['command']
        payload = {'command': f'0x{command:02X}', 'status': '0x00'}
        if command == 7:
            tlvs = []
            for item in preset['tlv']:
                tag = item['tag']
                if 'value' in item:
                    self.config[tag] = item['value']
                elif item.get('valueHex'):
                    self.config[tag] = int.from_bytes(bytes.fromhex(item['valueHex']), 'little')
                tlvs.append({'tag': f'0x{tag:02X}', 'valueHex': self.config[tag].to_bytes(5 if tag == 6 else 2 if tag == 21 else 1, 'little').hex()})
            payload['tlv'] = tlvs
        else:
            code = kwargs['permission_code']
            if command == 16:
                # Decode the actual dynamic bytes, not the requested identity.
                raw = bytes.fromhex(preset['dataHex'])
                decoded_code = raw[35:35+raw[34]].decode('ascii')
                assert decoded_code == code
                self.permissions[code] = deepcopy(kwargs['permission_data'])
            elif command == 17:
                assert bytes.fromhex(preset['dataHex'])[2:].decode('ascii') == code
                self.permissions.pop(code, None)
            elif command == 19:
                assert bytes.fromhex(preset['dataHex'])[4:].decode('ascii') == code
                found = self.permissions.get(code)
                payload['dataHex'] = '01000000'+permission_ble_data(found) if found else '00000000'
        return {'ok': True, 'published': {'payload': {'rawHex': preset.get('dataHex', '')}}, 'received': [{'payload': payload}]}

    def mqtt(self, session, cmd, data, case_id):
        mqtt_protocol.cmd_request(cmd, 'test-device', data)
        assert case_id in COMMAND_PRESETS
        self.calls.append(('mqtt', cmd, deepcopy(data)))
        payload = {'cmd': cmd, 'code': '000000'}
        keys = {'sound': 2, 'unlock': 3, 'lock': 4, 'keyboard': 5, 'sysTime': 6, 'openTimeout': 21}
        if cmd == 'setConfig':
            for section in data.values():
                for key,value in section.items(): self.config[keys[key]] = value
        elif cmd == 'getConfig':
            payload['data'] = {data: {key: self.config[tag] for key,tag in keys.items()}}
        elif cmd == 'insertPermission': self.permissions[data['code']] = deepcopy(data)
        elif cmd == 'delPermission': self.permissions.pop(data['code'], None)
        elif cmd == 'getPermission': payload['data'] = {'content': [deepcopy(self.permissions[data['code']])] if data['code'] in self.permissions else []}
        return {'ok': True, 'published': {'topic': 'test', 'payload': {'cmd': cmd, 'data': data}}, 'received': [{'payload': payload}]}


def session_for(monkeypatch, **body):
    device = Device()
    session = runtime.ConsistencySession('test', {'bleSessionId': 'mock', 'uuid': 'test-device', 'modelId': '002', 'permissionCode': '987654', 'openTimeoutSeconds': 37, **body})
    monkeypatch.setattr(session, '_run_ble', device.ble)
    monkeypatch.setattr(session, '_run_mqtt', device.mqtt)
    return session,device


@pytest.mark.parametrize('case', runtime.CONSISTENCY_CASES, ids=lambda case: case.id)
def test_all_consistency_cases_use_executable_presets_and_verify_actual_values(monkeypatch, case):
    session,device = session_for(monkeypatch)
    result = session._run_case(case, 'mqtt')
    assert result['passed'], result
    assert result['steps']
    assert all(step['passed'] for step in result['steps'])
    assert [step['protocol'] for step in result['steps']] == [call[0] for call in device.calls]
    assert device.permissions == {}
    if case.kind == 'config':
        assert len(result['steps']) == 6
        assert [call[0] for call in device.calls] == ['mqtt', 'mqtt', 'ble', 'ble', 'ble', 'mqtt']
        assert [device.calls[i][1] for i in (0, 1, 5)] == ['setConfig', 'getConfig', 'getConfig']
        assert device.calls[3][1] == case.ble_write_case
        assert device.calls[2][1] == device.calls[4][1] == case.ble_query_case
    if case.kind == 'permission':
        assert len(result['steps']) == 14
        assert [call[0] for call in device.calls if call[1] in {case.ble_write_case, 'insertPermission'}] == ['ble', 'mqtt']


def test_unsupported_model_and_missing_password_send_nothing(monkeypatch):
    case = runtime.PERMISSION_CASES[0]
    for body in ({'modelId': '004_FP'}, {'permissionCode': 'bad'}):
        session,device = session_for(monkeypatch, **body)
        result = session._run_case(case, 'mqtt')
        assert result['resultCategory'] in {'not-supported', 'skipped'}
        assert not device.calls


def test_existing_password_is_not_deleted_or_overwritten(monkeypatch):
    session,device = session_for(monkeypatch)
    original = {'code': '987654', 'type': 0, 'repeat': 16, 'times': 99}
    device.permissions['987654'] = original.copy()
    result = session._run_case(runtime.PERMISSION_CASES[0], 'mqtt')
    assert result['resultCategory'] == 'skipped'
    assert device.permissions['987654'] == original
    assert all(call[1] == 'getPermission' for call in device.calls)


def test_failed_query_never_means_permission_absent(monkeypatch):
    session,device = session_for(monkeypatch)
    monkeypatch.setattr(session, '_run_mqtt', lambda *args: {'ok': True, 'received': [{'payload': {'cmd': 'getPermission', 'code': '000000'}}]})
    result = session._run_case(runtime.PERMISSION_CASES[0], 'mqtt')
    assert not result['passed']
    assert len(result['steps']) == 1
    assert not device.calls


def test_permission_rule_mismatch_fails_and_cleans_only_created_password(monkeypatch):
    session,device = session_for(monkeypatch)
    device.permissions['123123'] = {'type': 0, 'code': '123123', 'repeat': 0}
    def mqtt(*args):
        result = device.mqtt(*args)
        if args[1] == 'getPermission' and '987654' in device.permissions:
            result['received'][0]['payload']['data']['content'][0]['repeat'] = 0
        return result
    monkeypatch.setattr(session, '_run_mqtt', mqtt)
    result = session._run_case(runtime.PERMISSION_CASES[2], 'mqtt')
    assert not result['passed']
    assert set(device.permissions) == {'123123'}
    assert any('删除' in step['name'] for step in result['steps'])
    assert any(not step['passed'] for step in result['steps'])


@pytest.mark.parametrize('fail_direction', ['mqtt', 'ble'])
def test_configuration_mismatch_stops_at_failed_query(monkeypatch, fail_direction):
    session,device = session_for(monkeypatch)
    if fail_direction == 'mqtt':
        def mqtt(*args):
            if args[1] == 'setConfig':
                return {'ok': True, 'received': [{'payload': {'cmd': 'setConfig', 'code': '000000'}}]}
            return device.mqtt(*args)
        monkeypatch.setattr(session, '_run_mqtt', mqtt)
    else:
        def ble(case_id, **kwargs):
            if case_id == 'config.soundOff':
                device.config[2] = 1
                return {'ok': True, 'received': [{'payload': {'command': '0x07', 'status': '0x00'}}]}
            return device.ble(case_id, **kwargs)
        monkeypatch.setattr(session, '_run_ble', ble)
    result = session._run_case(runtime.CONFIG_CASES[1], 'mqtt')
    assert not result['passed']
    assert len(result['steps']) == (2 if fail_direction == 'mqtt' else 5)
    assert result['steps'][-1]['actual'] == 1
    assert result['steps'][-1]['expected'] == 0


def test_permission_parser_does_not_match_sent_code_or_incomplete_list():
    result = {'ok': True, 'published': {'payload': {'data': {'code': '987654'}}}, 'received': [{'payload': {'cmd': 'getPermission', 'code': '000000', 'data': []}}]}
    assert permission_entries(result, 'mqtt') == []
    with pytest.raises(mqtt_protocol.ProtocolError):
        permission_entries({'ok': True, 'received': [{'payload': {'command': '0x13', 'status': '0x00', 'dataHex': '01000000'}}]}, 'ble')


def test_catalog_matches_actual_model_presets():
    catalog = runtime.list_consistency_cases()
    assert len(catalog) == 24
    assert len([case for case in catalog if case['category'] == '密码权限']) == 8
    assert all(case['supportedModels'] for case in catalog)
    assert next(case for case in catalog if case['id'] == 'query.sound')['supportedModels'] == ['001', '002']
    assert next(case for case in catalog if case['id'] == 'permission.passwordLifecycle')['supportedModels'] == ['001', '002']
    assert ble_preset_for_request('config.openTimeout20s', {'modelId': '001'}) is not None


def test_auto_lock_compound_value_uses_switch_without_delay():
    result = {'received': [{'payload': {'tlv': [{'tag': '0x04', 'valueHex': '0130750000'}]}}]}
    assert runtime._ble_tlv_value(result, '0x04') == 1


def test_start_uses_actual_ble_model_and_rejects_overlap(monkeypatch):
    from types import SimpleNamespace
    from automation import ble_runtime
    from automation.ble_profiles import BLE_MANUFACTURER_MODELS
    from automation.device_profiles import load_device_profile_catalog
    manufacturer = load_device_profile_catalog().resolve_model('002').profile.manufacturer_id
    ble = SimpleNamespace(connection_metadata={"matchedDevice": {"sn": "ABC123"}}, manufacturer_id=manufacturer, status=lambda: {'connected': True, 'authenticated': True})
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, 'mock', ble)
    monkeypatch.setattr(runtime, '_SESSIONS', {})
    monkeypatch.setattr(runtime.ConsistencySession, 'start', lambda self: None)
    body = {'broker': {'host': 'localhost'}, 'bleSessionId': 'mock', 'uuid': 'test-device', 'modelId': '001', 'caseIds': ['query.sound']}
    result = runtime.start_consistency_session(body)
    assert runtime._SESSIONS[result['sessionId']].body['modelId'] == '002'
    assert runtime._SESSIONS[result['sessionId']].body['uuid'] == 'ABC123'
    assert result['uuid'] == 'ABC123' and result['total'] == 1
    with pytest.raises(mqtt_protocol.ProtocolError, match='正在运行'):
        runtime.start_consistency_session(body)
    runtime._SESSIONS.clear()
    body.pop('uuid')
    body.pop('modelId')
    assert runtime.start_consistency_session(body)['uuid'] == 'ABC123'
    runtime._SESSIONS.clear()
    ble.connection_metadata = {}
    with pytest.raises(mqtt_protocol.ProtocolError, match='缺少设备 SN'):
        runtime.start_consistency_session(body)
    ble.status = lambda: {'connected': False, 'authenticated': True}
    with pytest.raises(mqtt_protocol.ProtocolError, match='连接并认证'):
        runtime.start_consistency_session(body)
    assert not runtime._SESSIONS



def test_dynamic_permission_data_cannot_change_case_constraint_kind():
    with pytest.raises(ble_protocol.ProtocolError, match='类型不一致'):
        ble_preset_for_request('whitelist.addPassword', {'modelId': '002', 'permissionCode': '987654', 'permissionData': {'code': '987654', 'type': 0, 'repeat': 16, 'times': 3}})


def test_execution_events_include_real_time_level_and_response_summary(monkeypatch):
    from datetime import datetime
    session, _ = session_for(monkeypatch)
    session._run_case(runtime.CONFIG_CASES[1], 'mqtt')
    events = session.payload()['events']
    assert all(datetime.fromisoformat(event['time']) for event in events)
    assert events[0]['kind'] == 'info'
    assert any(event['kind'] == 'ok' and 'code=000000' in event['message'] for event in events)
    assert any(event['kind'] == 'ok' and 'status=0x00' in event['message'] for event in events)
    assert all('返回' in event['message'] and 'ms' in event['message'] for event in events if event['kind'] == 'ok')


def test_random_parameters_generated_and_used_without_manual_input(monkeypatch):
    session, device = session_for(monkeypatch)
    session.body.pop('permissionCode')
    session.body.pop('openTimeoutSeconds')
    monkeypatch.setattr(runtime.secrets, 'randbelow', lambda limit: limit-1)
    result = session._run_case(runtime.CONFIG_CASES[0], 'mqtt')
    assert result['passed']
    assert result['parameters']['openTimeoutSeconds'] == 60
    assert device.config[21] == 60
    result = session._run_case(runtime.PERMISSION_CASES[0], 'mqtt')
    assert result['passed']
    assert result['parameters']['permissionCode'] == '999999'
    assert device.permissions == {}
    assert any(call[0] == 'mqtt' and call[1] == 'insertPermission' and call[2]['code'] == '999999' for call in device.calls)
