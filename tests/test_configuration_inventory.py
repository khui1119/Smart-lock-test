from copy import deepcopy

from automation.protocol_config_inventory import configuration_fields, attach_configuration_fields
from automation.case_generation_patterns import expand_case_drafts
from automation.protocol_case_generator import generate_case_drafts
from test_case_generation_patterns import source


TEXT = '''# MQTT 配置项说明
| MQTT配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| base.volume | Int | 5 | 音量0-10 |
| sys.heart_time | Int | 30 | 心跳间隔，最小30s |
| sys.sn | String | "" | 序列号，不可修改 |
| base.nir | Int | 80 | 暂不支持修改 |
| base.language | String | 国内版CN，国际版EN | 国内版不可修改，国际版支持EN |
| face.similarity | Int | 0.5 | 范围0-1，小数点后一位 |
| net.ssid | String | "" | WiFi必须传入ssid、pwd且不可为空 |
'''


def test_static_network_groups_required_fields_only_after_names_are_explicit():
    p = protocol()
    table = '''# 配置项
| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| net.dhcp | Int | 2 | dhcp为1：静态IP，ip、gateway、mask、dns必须传入；dhcp为2：无须传入其余参数 |
| net.ip | String | "" | IP |
| net.mask | String | "" | 掩码 |
| net.gateway | String | "" | 网关 |
| net.dns | String | "" | DNS |
'''
    p['metadata']['mqttDetails']['configurationFields'] = configuration_fields('spec', table)
    result, summary = expand_case_drafts(p, [{'caseId': 'base', **p['examples'][0]}])
    static = [row for row in result if row.get('configurationTest', {}).get('runtimeNetwork')]
    assert len(static) == 1
    assert static[0]['request']['data']['net'] == {'dhcp': 1, 'ip': '{{localNetwork.ip}}',
        'mask': '{{localNetwork.mask}}', 'gateway': '{{localNetwork.gateway}}', 'dns': '{{localNetwork.dns}}'}
    assert static[0]['configurationTest']['restore'] and static[0]['dangerous']
    p['metadata']['mqttDetails']['configurationFields'][0]['description'] = table.replace('mask', 'subnetMask')
    result, _ = expand_case_drafts(p, [{'caseId': 'base', **p['examples'][0]}])
    assert not any(row.get('configurationTest', {}).get('runtimeNetwork') for row in result)


def protocol():
    p = source()
    p['metadata']['features'] = [{'id': 'setConfig', 'label': '配置修改', 'interfaceType': '指令'}]
    p['examples'] = [{'featureId': 'setConfig', 'request': {'cmd': 'setConfig', 'data': {'sys': {'sn': 'sample'}}},
                      'expectedResponse': {'code': '000000', 'serialNo': 'example'}, 'expectedStatus': 'success'}]
    p['metadata']['mqttDetails']['configurationFields'] = configuration_fields('spec', TEXT)
    return p


def test_inventory_includes_missing_sample_fields_excludes_readonly_and_keeps_uncertainty_specific():
    p = protocol()
    baseline = [{'caseId': 'base', **p['examples'][0]}]
    result, summary = expand_case_drafts(p, baseline)
    generated = {'.'.join(d['generation']['path'][1:]): d for d in result if 'generation' in d}
    assert set(generated) == {'base.volume', 'sys.heart_time', 'face.similarity'}
    assert generated['sys.heart_time']['request']['data'] == {'sys': {'heart_time': 30}}
    assert generated['base.volume']['expectedResponse'] == {'code': '000000'}
    assert generated['base.volume']['expectedStatus'] == 'success'
    assert not generated['base.volume']['requiresSpecification']
    assert all(not d['executable'] for d in generated.values())
    assert '型号/版本' in str(summary['coverageGaps'])
    assert generated['face.similarity']['request']['data'] == {'face': {'similarity': 0.5}}
    assert '整组示例' in str(summary['coverageGaps'])
    assert '配套参数' in str(summary['coverageGaps'])
    assert result == expand_case_drafts(p, baseline)[0]


def test_single_group_without_inventory_still_gets_every_leaf_with_explicit_missing_evidence():
    p = protocol()
    p['metadata']['mqttDetails'].pop('configurationFields')
    baseline = [{'caseId': 'base', **p['examples'][0]}]
    baseline[0]['request']['data'] = {'base': {'volume': 5, 'screenOff': 1}}
    result, summary = expand_case_drafts(p, baseline)
    assert len(result) == 1
    assert len(summary['coverageGaps']) == 2
    assert all('未说明' in d['reasons'][0] for d in summary['coverageGaps'])


def test_same_leaf_names_and_scoped_inventories_do_not_cross_commands():
    p = protocol()
    rows = p['metadata']['mqttDetails']['configurationFields']
    rows.append({'path': 'other.volume', 'scope': 'anotherCommand', 'writable': True, 'default': 7})
    result, summary = expand_case_drafts(p, [{'caseId': 'base', **p['examples'][0]}])
    assert not any('other.volume' in d.get('title', '') for d in result)


def test_configuration_attach_preserves_existing_protocol_fields():
    original = {'fields': {'mqttDetails': {'topics': {'x': 'y'}}}}
    enriched = attach_configuration_fields(deepcopy(original), [('spec', TEXT)])
    assert enriched['fields']['mqttDetails']['topics'] == {'x': 'y'}
    assert len(enriched['fields']['mqttDetails']['configurationFields']) == 7


def test_inventory_still_generates_each_field_when_success_example_or_data_is_missing():
    p = protocol()
    for baseline in ([], [{'caseId': 'base', 'featureId': 'setConfig', 'request': {'cmd': 'setConfig'},
                           'expectedResponse': {'code': 'failure'}, 'expectedStatus': 'failure'}]):
        result, summary = expand_case_drafts(p, baseline)
        config = [d for d in result if d.get('generation', {}).get('rule', '').startswith('配置字段 ')]
        assert not config
        assert sum('配置字段' in d['title'] for d in summary['coverageGaps']) == 5


def test_switch_and_enum_values_follow_document_not_field_names():
    from automation.protocol_config_inventory import configuration_options
    def options(description, default=1):
        return configuration_options({'type': 'integer', 'default': default, 'description': description})
    assert options('开关 1开 0关') == [0, 1]
    assert options('是否显示 ip 1显示 0 隐藏') == [0, 1]
    assert options('云证开关 3:云证获取 1:物理卡号') == [1, 3]
    assert options('语音 0:"无语音", 1:"名字", 2:"问候语"') == [0, 1, 2]
    assert options('可选 0, 1, 2') == [0, 1, 2]
    assert options('心跳间隔，最小30s', 30) == []
    assert options('熄屏时间，单位分钟，0从不', 0) == []


def test_generator_includes_both_switch_states_and_restart_config():
    p = protocol()
    p['metadata']['mqttDetails']['configurationFields'] = [
        {'path': 'sys.enabled', 'type': 'integer', 'default': 1, 'writable': True, 'description': '开关1开0关'},
        {'path': 'mqtt.addr', 'type': 'string', 'default': 'sample:1883', 'writable': True},
        {'path': 'ntp.server', 'type': 'string', 'default': 'time.example', 'writable': True, 'notes': ['修改后自动重启']},
    ]
    rows, _ = expand_case_drafts(p, generate_case_drafts(p))
    toggles = [r for r in rows if r.get('configurationTest', {}).get('path') == ['sys', 'enabled']]
    assert {r['request']['data']['sys']['enabled'] for r in toggles} == {0, 1}
    assert all(r['configurationTest']['restore'] for r in toggles)
    addr = next(r for r in rows if r.get('configurationTest', {}).get('path') == ['mqtt', 'addr'])
    assert addr['request']['data']['mqtt']['addr'] == '{{mqttAddress}}'
    ntp = next(r for r in rows if r.get('configurationTest', {}).get('path') == ['ntp', 'server'])
    assert ntp['configurationTest']['reconnect'] and ntp['dangerous']
