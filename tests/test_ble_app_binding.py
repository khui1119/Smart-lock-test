"""User-supplied APP binding frames, replayed without connecting hardware."""
import time
from types import SimpleNamespace

import pytest

import ble_protocol as ble
from automation import ble_runtime as runtime
from automation.case_definitions import BLE_PRESETS, list_ble_cases
from automation.device_profiles import load_device_profile_catalog


SAMPLES = {
    'appBinding.bind': (
        '55AA0F1200000030020B0001011102064541384244381ED2',
        '55AA0F00130000003002000B0001011102064541384244381ED3',
    ),
    'appBinding.unbind': (
        '55AA0F1200000030020B0001011002064541384244381FD2',
        '55AA0F00130000003002000B0001011002064541384244381FD3',
    ),
}
BOUND = bytes.fromhex('55AA0F000B000000300100030005010107CB')
# Synthetic binding details; no real device identifiers.
EXTENDED_BOUND = ble.build_response(0x0F, 0, ble.OUTER_P3_TRANSPARENT +
    ble.build_response(0x01, 0, bytes.fromhex('050E0200') + b'ABC123' + bytes.fromhex('AABBCCDDEEFF'), b''))
EXTENDED_UNBOUND = ble.build_response(0x0F, 0, ble.OUTER_P3_TRANSPARENT +
    ble.build_response(0x01, 0, bytes.fromhex('050E') + bytes(14), b''))
UNBOUND = bytes.fromhex('55AA0F0700000030FF0000FFC7')


@pytest.mark.parametrize('case_id', SAMPLES)
def test_app_binding_frames_match_user_samples_and_echo(case_id):
    request_hex, reply_hex = SAMPLES[case_id]
    built = runtime.build_ble_message({'caseId': case_id, 'uuid': 'EA8BD8', 'ble': {'headerMode': 'none'}})
    assert built['payload']['rawHex'].replace(' ', '') == request_hex
    reply = ble.parse_outer_response(reply_hex)
    assert reply.ok and reply.command == 2
    assert reply.data.hex().upper() == built['payload']['dataHex'].replace(' ', '')
    assert BLE_PRESETS[case_id]['dangerous'] is True


@pytest.mark.parametrize('case_id', SAMPLES)
def test_app_binding_always_uses_connected_sn_without_target(case_id, monkeypatch):
    monkeypatch.setitem(runtime.BLE_SESSIONS, 'offline', SimpleNamespace(
        connection_metadata={'matchedDevice': {'sn': 'EA8BD8'}}))
    built = runtime.build_ble_message({'caseId': case_id, 'uuid': '999999', 'sessionId': 'offline', 'ble': {'headerMode': 'none'}})
    assert built['payload']['rawHex'].replace(' ', '') == SAMPLES[case_id][0]
    with pytest.raises(ble.ProtocolError, match='SN'):
        runtime.build_ble_message({'caseId': case_id, 'uuid': '12345'})


def test_catalog_and_runtime_distinguish_device_and_app_binding(monkeypatch):
    visible = {c['id']: c for c in list_ble_cases()}
    catalog = load_device_profile_catalog(strict=True)
    for model in ('001', '002', '004_FP', 'K004'):
        profile = catalog.get_profile(model)
        monkeypatch.setitem(runtime.BLE_SESSIONS, 'offline', SimpleNamespace(manufacturer_id=profile.manufacturer_id))
        for case_id in ('bind.bindApp', 'bind.unbindApp', 'appBinding.bind', 'appBinding.unbind', 'devInfo.queryBindStatus'):
            assert case_id in visible
            decision = runtime.ble_case_eligibility({'caseId': case_id, 'sessionId': 'offline', 'modelId': '001'})
            assert decision['modelId'] == model
            assert decision['sendAllowed'] is (model != '002' or not case_id.startswith('bind.'))
    monkeypatch.setitem(runtime.BLE_SESSIONS, 'offline', SimpleNamespace(manufacturer_id=4))
    monkeypatch.setattr(runtime, 'run_ble_visual_case', lambda _: pytest.fail('002 device binding reached transport'))
    assert runtime.run_ble_visual_case_with_profile({'caseId': 'bind.bindApp', 'sessionId': 'offline'})['sent'] is False


def test_short_reply_preserves_non_success_until_query_context():
    payload = ble.parse_outer_response(UNBOUND).as_dict()
    assert payload['command'] == '0xFF'
    assert payload['status'] != '0x00'
    assert payload['shortUnboundReply'] is True
    assert not ble.parse_outer_response(UNBOUND).ok
    assert ble.parse_outer_response(BOUND).as_dict()['tlv'][0]['valueHex'] == '01'
    generic = ble.build_response(0x0F, 0, ble.OUTER_P3_TRANSPARENT + ble.build_response(0xFF, 0xFF, b'', b''))
    assert 'shortUnboundReply' not in ble.parse_outer_response(generic).as_dict()


@pytest.mark.parametrize('split', range(1, len(UNBOUND)))
def test_fragmented_short_reply_and_following_normal_frame(split):
    frames, pending = runtime.split_ble_notify_frames([UNBOUND[:split], UNBOUND[split:] + BOUND])
    assert frames == [UNBOUND, BOUND]
    assert pending == b''
    assert runtime.ble_command_response_received([UNBOUND[:split], UNBOUND[split:]], 1)


@pytest.mark.parametrize('index', [3, 8, 11, 12])
def test_corrupted_short_reply_never_becomes_unbound(index):
    bad = bytearray(UNBOUND)
    bad[index] ^= 1
    with pytest.raises(ble.ProtocolError):
        ble.parse_outer_response(bad)
    assert not runtime.ble_command_response_received([bad], 1)


def test_collected_short_reply_retains_full_raw_evidence():
    session = runtime.BleConnectionSession.__new__(runtime.BleConnectionSession)
    session.write_uuid = 'offline'
    session.notify_uuid = 'offline'
    frame = ble.build_case_request(BLE_PRESETS['devInfo.queryBindStatus'], {'headerMode': 'none'})
    result = session._collected_result(frame, time.time(), [UNBOUND[:5], UNBOUND[5:]])
    reply = result['received'][0]['payload']
    assert reply['shortUnboundReply'] is True
    assert reply['outerRawHex'].replace(' ', '') == UNBOUND.hex().upper()


def test_binding_query_and_echo_verdicts_cover_full_frontend_path():
    import json
    from test_ble_empty_query_results import run_judgement
    payloads = [ble.parse_outer_response(raw).as_dict() for raw in (BOUND, UNBOUND, EXTENDED_BOUND, EXTENDED_UNBOUND)]
    results = run_judgement('(() => {' + f'const payloads={json.dumps(payloads)};' + """
      const query={command:'0x01',dataHex:'0500'};
      const item={id:'devInfo.queryBindStatus',cmd:'0x01',matchData:'0500'};
      return payloads.map(payload=>{
        const result={ok:true,received:[{payload}]};
        return {reply:judgeResult(result,query,'0x00'),data:judgeBleCaseData(item,{cmd:'0x01'},result),
          unrelated:judgeResult(result,{command:'0x07',dataHex:'1600'},'0x00'),
          bound:judgeClosure([{kind:'appBindingState',label:'APP查询',expected:{valueHex:'01',code:'0x00'},request:{cmd:'0x01'},built:{payload:query},result}]),
          unbound:judgeClosure([{kind:'appBindingState',label:'APP查询',expected:{valueHex:'00',code:'0x00'},request:{cmd:'0x01'},built:{payload:query},result}])};
      });})()""")
    for i, verdicts in enumerate(results):
        assert verdicts['reply']['passed'] and verdicts['data']['passed']
        assert verdicts['bound']['passed'] is (i in (0, 2))
        assert verdicts['unbound']['passed'] is (i in (1, 3))
    assert not results[1]['unrelated']['passed']
    for request_hex, reply_hex in SAMPLES.values():
        payload = ble.parse_outer_response(reply_hex).as_dict()
        verdicts = run_judgement('(() => {' + f'const payload={json.dumps(payload)};' + """
          const sent={command:'0x02',dataHex:payload.dataHex};
          return ['',payload.dataHex,'0101100206303030303030'].map(dataHex=>judgeResult(
            {ok:true,received:[{payload:{...payload,dataHex}}]},sent,'0x00'));
        })()""")
        assert [v['passed'] for v in verdicts] == [False, True, False]


def test_invalid_binding_query_data_and_generic_errors_fail():
    import json
    from test_ble_empty_query_results import run_judgement
    payloads = [
        {'command':'0x01','status':'0x00','tlv':[]},
        *[{'command':'0x01','status':'0x00','tlv':[{'tag':'0x05','length':1,'valueHex':value}]} for value in ('','02','0001')],
        {'command':'0xFF','status':'0xFF','dataHex':''},
    ]
    verdicts = run_judgement(f'{json.dumps(payloads)}.map(payload=>judgeResult({{ok:true,received:[{{payload}}]}},{{command:"0x01",dataHex:"0500"}},"0x00"))')
    assert all(not verdict['passed'] for verdict in verdicts)


def test_app_bindings_use_state_readback_but_device_bindings_do_not():
    from test_ble_empty_query_results import run_judgement
    result = run_judgement("['appBinding.bind','appBinding.unbind','bind.bindApp','bind.unbindApp'].map(id=>buildBleVerificationRequests({id},{presets:{},buildRequest:id=>({caseId:id,cmd:'0x01'})}))")
    assert result[0][0]['expected']['valueHex'] == '01'
    assert result[1][0]['expected']['valueHex'] == '00'
    assert result[2:] == [[], []]


def test_extended_binding_business_text_and_invalid_shapes():
    import json
    from test_ble_empty_query_results import run_judgement
    assert ble.decode_ble_tlv_business_text(1, 5, bytes.fromhex('0200') + b'ABC123' + bytes.fromhex('AABBCCDDEEFF')) == '绑定状态：已绑定（扩展绑定信息）'
    assert ble.decode_ble_tlv_business_text(1, 5, bytes(14)) == '绑定状态：未绑定（扩展绑定信息）'
    valid = '0200' + '41' * 12
    invalid = [
        {'length':14,'valueHex':'00'*13},
        {'length':14,'valueHex':'00'*15},
        {'length':13,'valueHex':'00'*14},
        {'length':14,'valueHex':'00'*13+'01'},
        {'length':14,'valueHex':valid[:-2]},
        {'length':14,'valueHex':valid+'00'},
        {'length':13,'valueHex':valid},
        {'length':14,'valueHex':'0300'+valid[4:]},
        {'length':14,'valueHex':'0201'+valid[4:]},
        {'length':14,'valueHex':valid[:-2]+'ZZ'},
    ]
    verdicts = run_judgement(f'{json.dumps(invalid)}.map(binding=>judgeResult({{ok:true,received:[{{payload:{{command:"0x01",status:"0x00",tlv:[{{tag:"0x05",...binding}}]}}}}]}},{{command:"0x01",dataHex:"0500"}},"0x00"))')
    assert all(not verdict['passed'] for verdict in verdicts)
