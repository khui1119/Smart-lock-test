from copy import deepcopy

from automation.protocol_catalog import _matches, ProtocolDraft
from automation.protocol_schema_evidence import common_field_schema, example_schema, documented_envelope


def test_documented_exceptions_are_scoped_and_do_not_validate_against_edited_values():
    rows = [{'scope': 'common', 'name': 'data', 'type': 'object', 'required': True}]
    fields = {'mqttDetails': {'topicMode': 'per_operation', 'requestParameters': rows},
              'requestSchema': common_field_schema(rows), 'features': [
                  {'id': 'array', 'documentExamples': {'request': [{'value': {'data': []}}]}},
                  {'id': 'empty', 'documentExamples': {'request': [{'value': {'uuid': 'x'}}]}}]}
    schema = example_schema(fields, {'featureId': 'array'}, 'request')
    assert not _matches({'data': []}, schema, 'request')
    assert _matches({'data': 'wrong'}, schema, 'request')
    assert _matches({}, schema, 'request')
    assert not _matches({}, example_schema(fields, {'featureId': 'empty'}, 'request'), 'request')
    assert _matches({'data': []}, example_schema(fields, {'featureId': 'other'}, 'request'), 'request')
    manual = deepcopy(fields)
    manual['requestSchema']['additionalProperties'] = False
    assert example_schema(manual, {'featureId': 'array'}, 'request') == manual['requestSchema']


def test_broken_nested_json_keeps_documented_envelope_without_repairing_payload():
    row = {'raw': '{"uuid":"x","data":[{"extra":{"x":xxxx}}],"time":1}', 'error': 'JSON invalid'}
    assert documented_envelope(row) == {'uuid': 'x', 'data': [], 'time': 1}
    assert row['error'] == 'JSON invalid'
    assert documented_envelope({'raw': '{"data":['}) == {}


def test_existing_draft_removes_only_example_caption_rows_without_overwriting_source():
    caption = {'scope': 'one', 'name': '发送示例：', 'type': '', 'required': None, 'description': ''}
    real = {**caption, 'name': 'actualField'}
    payload = {'draftId': 'd', 'sourceReference': 'doc', 'fields': {
        'mqttDetails': {'topicMode': 'per_operation', 'requestParameters': [caption, real]}}, 'fieldEvidence': {}, 'examples': []}
    draft = ProtocolDraft.from_dict(payload)
    assert draft.fields['mqttDetails']['requestParameters'] == [real]
    assert payload['fields']['mqttDetails']['requestParameters'] == [caption, real]
