"""Rear MCU recovery keeps BLE connected for both 002 aliases."""
import threading
from types import SimpleNamespace

import pytest
from automation import ble_runtime


@pytest.mark.parametrize('model', ['002', 'L002'])
@pytest.mark.parametrize('recovers', [True, False])
def test_rear_upgrade_waits_then_polls_without_reconnecting(monkeypatch, model, recovers):
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.device_type = model
    session.write_uuid, session.notify_uuid = 'write', 'notify'
    session.events = []
    session.command_lock = threading.Lock()
    session.client = SimpleNamespace(is_connected=True)
    session.keepalive_task = object()
    heartbeat = session.keepalive_task
    session._drain_messages = lambda: None
    session.reconnect_after_device_restart = lambda *_: pytest.fail('Rear upgrade must not reconnect BLE')
    clock = [0.0]
    order = []
    def sleep(seconds):
        clock[0] += seconds
        order.append(('wait', seconds))
    monkeypatch.setattr(ble_runtime, 'time', SimpleNamespace(time=lambda:clock[0], monotonic=lambda:clock[0], sleep=sleep))
    frame = SimpleNamespace(command=0xA6)
    monkeypatch.setattr(ble_runtime, 'build_ble_resource_flow_frames', lambda *_: [('finish', frame, True)])
    session._write_and_collect_unlocked = lambda *_args, **_kwargs: {
        'published':{'payload':{}},'received':[{'payload':{'command':'0xA6','status':'0x00'}}],'elapsedMs':0,
    }
    count = [0]
    def query(preset, timeout):
        count[0] += 1
        order.append(('query', clock[0]))
        assert preset['dataHex'] == '0800'
        if count[0] > 1:
            assert clock[0] >= 5
        if count[0] == 2 or (count[0] > 1 and not recovers):
            raise ble_runtime.ble_protocol.ProtocolError('rear MCU temporarily unavailable')
        version = 'new' if count[0] >= 4 else 'old'
        return {'version':version,'result':{'published':{'payload':{}},'received':[],'elapsedMs':0}}
    session._query_resource_version = query
    result = session.run_resource_flow({'fileType':2}, {'expectedVersion':'new','communicationRecoveryTimeout':6}, {}, 1)
    assert result['ok'] is recovers
    assert session.client.is_connected
    assert session.keepalive_task is heartbeat
    assert ('wait',5.0) in order
    assert not any('重连' in step['label'] or '重新扫描' in step['label'] for step in result['steps'])
    if recovers:
        assert result['steps'][-1]['actualVersion'] == 'new'
        assert count[0] == 4
    else:
        assert result['stopBatch'] is True
        assert result['errorCode'] == 'FIRMWARE_COMMUNICATION_NOT_RECOVERED'
        assert '通讯恢复' in result['error']
