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
    result, _ = expand_case_drafts(p, baseline, builtin_presets={})
    generated = {'.'.join(d['generation']['path'][1:]): d for d in result if 'generation' in d}
    assert set(generated) == {'base.volume', 'sys.heart_time', 'base.language', 'face.similarity', 'net.ssid'}
    assert generated['sys.heart_time']['request']['data'] == {'sys': {'heart_time': 30}}
    assert generated['base.volume']['expectedResponse'] == {'code': '000000'}
    assert generated['base.volume']['expectedStatus'] == 'success'
    assert not generated['base.volume']['requiresSpecification']
    assert all(not d['executable'] for d in generated.values())
    assert '型号/版本' in str(generated['base.language']['reviewRequirements'])
    assert '整数' in str(generated['face.similarity']['reviewRequirements'])
    assert '配套参数' in str(generated['net.ssid']['reviewRequirements'])
    assert result == expand_case_drafts(p, baseline, builtin_presets={})[0]


def test_single_group_without_inventory_still_gets_every_leaf_with_explicit_missing_evidence():
    p = protocol()
    p['metadata']['mqttDetails'].pop('configurationFields')
    baseline = [{'caseId': 'base', **p['examples'][0]}]
    baseline[0]['request']['data'] = {'base': {'volume': 5, 'screenOff': 1}}
    result, _ = expand_case_drafts(p, baseline, builtin_presets={})
    assert len(result) == 3
    assert all('未说明' in d['reviewRequirements'][0] for d in result[1:])


def test_same_leaf_names_and_scoped_inventories_do_not_cross_commands():
    p = protocol()
    rows = p['metadata']['mqttDetails']['configurationFields']
    rows.append({'path': 'other.volume', 'scope': 'anotherCommand', 'writable': True, 'default': 7})
    result, _ = expand_case_drafts(p, [{'caseId': 'base', **p['examples'][0]}], builtin_presets={})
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
        result, _ = expand_case_drafts(p, baseline, builtin_presets={})
        config = [d for d in result if d.get('generation', {}).get('rule', '').startswith('配置字段 ')]
        assert len(config) == 5
        assert all(d['requiresSpecification'] and d['expectedStatus'] == 'unknown' for d in config)
