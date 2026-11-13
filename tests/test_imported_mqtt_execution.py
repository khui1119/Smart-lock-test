from copy import deepcopy
from types import SimpleNamespace

import pytest

from automation.imported_mqtt_execution import prepare_case, run_case, materialize_images
from automation.mqtt_runtime import _reply_matches
from automation.protocol_case_generator import generate_case_drafts
from test_protocol_binding_gates import _bound_document


def context():
    document = _bound_document('mqtt')
    published = document['catalog']['published'][0]
    draft = generate_case_drafts(published)[0]
    draft.update(modelId='001', request={'cmd': 'read', 'uuid': '{{uuid}}', 'serialNo': '{{serialNo}}', 'time': '{{time}}', 'data': ''},
                 expectedResponse={'code': '000000'}, expectedStatus='success', review={'status': 'confirmed'},
                 requestTopic='v2/{{uuid}}/request', responseTopic='v2/{#uuid}/reply')
    profiles = SimpleNamespace(resolve_model=lambda model: SimpleNamespace(blocked=False, profile=SimpleNamespace(protocol_types=['mqtt'])))
    request = {'modelId': '001', 'caseId': draft['caseId'], 'uuid': 'current-device', 'broker': {'host': 'unused'},
               'request': {'cmd': 'evil'}, 'expectedResponse': {'code': 'evil'}, 'topic': 'evil'}
    return request, document, {'drafts': [draft]}, profiles


def test_server_uses_saved_template_dynamic_envelope_topics_and_authoritative_verdict():
    args = context()
    sent = []
    def execute(body, message, reply_topic):
        sent.append(message)
        assert set(body) == {'broker', 'uuid', 'direction'}
        assert message.topic == 'v2/current-device/request' and reply_topic == 'v2/current-device/reply'
        assert message.payload['cmd'] == 'read' and isinstance(message.payload['time'], int)
        return {'ok': True, 'primaryReply': {'payload': {'code': '000000'}}}
    result = run_case(*args, execute=execute)
    assert result['protocolVerdict']['passed']
    assert result['generatedVerdict']['resultCategory'] == 'manual-verification'
    assert '{{' not in str(sent[0].payload)


@pytest.mark.parametrize('fault', ['review', 'version', 'model', 'deleted', 'static', 'workflow', 'sign'])
def test_rejects_before_publish(fault):
    request, document, drafts, profiles = context()
    draft = drafts['drafts'][0]
    if fault == 'review': draft.pop('review')
    if fault == 'version': draft['protocolVersion'] = 'stale'
    if fault == 'model': request['modelId'] = 'other'
    if fault == 'static': draft['request']['serialNo'] = 'sample'
    if fault == 'workflow': draft['caseType'] = 'workflow'
    if fault == 'sign': draft['request']['sign'] = 'sample-sign'
    if fault == 'deleted': document['catalog'].setdefault('recycleBin', []).append({'modelId': '001', 'kind': 'case', 'transport': 'mqtt', 'itemId': draft['caseId']})
    with pytest.raises(ValueError):
        run_case(request, document, drafts, profiles, execute=lambda *args: pytest.fail('must not publish'))


def test_range_response_and_data_mismatch_are_not_silently_passed():
    args = context()
    draft = args[2]['drafts'][0]
    draft.update(expectedResponse={'code': '200000-299999'}, expectedStatus='failure', generation={'expectedCodeMatch': 'range'})
    assert run_case(*args, execute=lambda *a: {'primaryReply': {'payload': {'code': '200023'}}})['protocolVerdict']['passed']
    draft['expectedResponse']['data'] = {'value': 1}
    assert not run_case(*args, execute=lambda *a: {'primaryReply': {'payload': {'code': '200023', 'data': {'value': 2}}}})['protocolVerdict']['passed']


def test_exact_reply_correlation_rejects_retained_and_foreign_messages():
    item = {'topic': 'reply', 'payload': {'serialNo': '123', 'uuid': 'device', 'cmd': 'read', 'code': '000000'}}
    assert _reply_matches(item, 'reply', '123', 'device', 'read')
    for key, value in [('serialNo', 'old'), ('uuid', 'other'), ('cmd', 'other')]:
        changed = deepcopy(item); changed['payload'][key] = value
        assert not _reply_matches(changed, 'reply', '123', 'device', 'read')
    assert not _reply_matches({**item, 'retain': True}, 'reply', '123', 'device', 'read')


def test_images_fill_only_template_slots_and_missing_resources_block():
    import base64
    image = base64.b64encode(b'\xff\xd8\xffimage').decode()
    payload = {'data': [{'base64': '{{base64}}'}, {'base64': '{{base64:second}}'}]}
    snapshot = {'images': {'first': image, 'second': image}, 'mode': 'sequence'}
    assert materialize_images(payload, snapshot)['data'] == [{'base64': image}, {'base64': image}]
    with pytest.raises(ValueError): materialize_images(payload, {})
    with pytest.raises(ValueError): materialize_images({'url': '{{firmwareUrl}}'}, {})


def test_transport_subscribes_custom_topic_and_selects_exact_nonretained_reply():
    from automation import mqtt_runtime
    from test_mqtt_runtime import FAKE_MQTT, FakeClient
    request, document, drafts, profiles = context()
    request['timeout'] = 0.1
    _, message, topic = prepare_case(request, document, drafts, profiles)
    session = mqtt_runtime.MqttBatchSession(request, FAKE_MQTT)
    client = FakeClient.instances[-1]
    def emit(client, sent_topic, payload):
        reply = {key: payload[key] for key in ('uuid', 'serialNo', 'cmd')}
        client.emit(topic, {**reply, 'serialNo': payload['serialNo'][:4], 'code': 'bad-prefix'})
        client.emit(topic, {**reply, 'code': 'bad-retained'}, retain=True)
        client.emit(topic, {**reply, 'code': '000000'})
    client.publish_hook = emit
    try:
        result = session.execute(request, message, reply_topic=topic)
        assert result['primaryReply']['payload']['code'] == '000000'
        assert client.actions.index('suback:' + topic) < client.actions.index('publish:read')
    finally:
        session.stop()


def test_service_uses_injected_account_documents_without_reading_local_data(monkeypatch):
    from automation import mqtt_service, protocol_catalog_service, generated_case_draft_service
    request, document, drafts, profiles = context()
    monkeypatch.setattr(protocol_catalog_service, 'local_api', lambda *a, **k: pytest.fail('local catalog read'))
    monkeypatch.setattr(generated_case_draft_service, 'local_api', lambda *a, **k: pytest.fail('local drafts read'))
    monkeypatch.setattr(mqtt_service, 'import_paho', lambda: None)
    monkeypatch.setattr(mqtt_service, 'execute_mqtt_case', lambda body, message, mqtt, **kw:
        {'primaryReply': {'payload': {'code': '000000'}}, 'replyTopic': kw['reply_topic']})
    result = mqtt_service.run_mqtt_case_with_profile(request, protocol_catalog_document=document,
        generated_case_document=drafts, profile_catalog=profiles)
    assert result['protocolVerdict']['passed']
    message = mqtt_service.build_published_message(request, document, generated_case_document=drafts, profile_catalog=profiles)
    assert message.payload['cmd'] == 'read'


def test_local_runner_routes_imported_cases_through_reviewed_executor(monkeypatch):
    import mqtt_visual_runner
    from automation import mqtt_service
    request, document, drafts, profiles = context()
    request['modelId'] = drafts['drafts'][0]['modelId'] = 'VF105'
    document['catalog']['bindings'][0]['modelId'] = 'VF105'
    monkeypatch.setattr(mqtt_service, '_generated_context', lambda *a: (document, drafts, profiles))
    monkeypatch.setattr(mqtt_service, 'import_paho', lambda: None)
    sent = []
    def execute(body, message, mqtt, **kwargs):
        sent.append(message)
        return {'primaryReply': {'payload': {'code': '000000'}}}
    monkeypatch.setattr(mqtt_service, 'execute_mqtt_case', execute)
    result = mqtt_visual_runner.run_mqtt_case_with_profile(request)
    assert result['protocolVerdict']['passed'] and len(sent) == 1
    drafts['drafts'][0].pop('review')
    with pytest.raises(ValueError):
        mqtt_visual_runner.run_mqtt_case_with_profile(request)
    assert len(sent) == 1


def test_catalog_and_executor_share_template_eligibility():
    from automation.generated_case_draft_service import operate, empty_document
    from automation.imported_mqtt_execution import execution_issue
    request, document, drafts, profiles = context()
    draft = drafts['drafts'][0]
    draft['review'].update(reviewer='test', reviewedAt='2026-11-13T00:00:00Z')
    for invalid in (False, True):
        draft['request']['sign'] = 'static-sign' if invalid else ''
        _, listed = operate({**empty_document(), **drafts}, 'list', {}, protocol_document=document)
        assert listed['reviewChecks'][0]['executionReason'] == execution_issue(draft)
        assert bool(listed['reviewChecks'][0]['executionReason']) == invalid
