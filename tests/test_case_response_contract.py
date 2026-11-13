from automation.case_response_contract import use_document_contract, compare_response
from automation.case_runtime_fields import runtime_template
from automation.protocol_case_generator import generate_case_drafts
from automation.generated_case_draft_service import _draft
from automation.protocol_catalog import CatalogError
from test_protocol_binding_gates import _bound_document
import pytest


def fixture():
    protocol = _bound_document('mqtt')['catalog']['published'][0]
    protocol['metadata']['features'] = [{'id': 'getConfig', 'interfaceType': '指令'}]
    protocol['metadata']['responseSchema'] = {'type': 'object', 'required': ['code', 'data', 'time'],
        'properties': {'code': {'type': 'string'}, 'data': {'type': 'object'}, 'time': {'type': 'integer'}}}
    protocol['examples'] = [{'featureId': 'getConfig', 'request': {'uuid': 'sample', 'serialNo': 'sample', 'data': ''},
        'expectedResponse': {'code': '000000', 'time': 1701061767, 'message': 'success', 'data': {'nfc': {'nfcEn': 1}}},
        'expectedStatus': 'success'}]
    draft = runtime_template(generate_case_drafts(protocol)[0])
    return protocol, draft


def test_document_example_is_not_a_fixed_configuration_or_timestamp_assertion():
    protocol, draft = fixture()
    corrected = use_document_contract(draft, protocol)
    assert corrected['expectedResponse'] == {'code': '000000'}
    assert corrected['responseExample'] == draft['expectedResponse']
    actual = {'code': '000000', 'time': 1794554825, 'data': {'sys': {'nfc': 1}, 'base': {'volume': 10}}}
    assert compare_response(corrected, actual)['passed']
    assert not compare_response(draft, actual)['passed']
    assert use_document_contract(corrected, protocol) == corrected


@pytest.mark.parametrize('payload,field', [
    ({'code': '100000', 'data': {}, 'time': 1}, 'code'),
    ({'code': '000000', 'time': 1}, 'data'),
    ({'code': '000000', 'data': [], 'time': 1}, 'data'),
    ({'code': '000000', 'data': {}, 'time': 'old'}, 'time'),
])
def test_contract_still_checks_codes_required_fields_and_types(payload, field):
    protocol, draft = fixture()
    result = compare_response(use_document_contract(draft, protocol), payload)
    assert not result['passed'] and field in result['message']


def test_manual_expectations_and_requests_are_preserved_and_mismatch_values_not_exposed():
    protocol, draft = fixture()
    draft['expectedResponse'] = {'code': '000000', 'data': {'password': 'private-expected'}}
    assert use_document_contract(draft, protocol) == draft
    result = compare_response(draft, {'code': '000000', 'data': {'password': 'private-actual'}})
    assert not result['passed'] and 'data.password' in result['message']
    assert 'private' not in result['message']
    protocol, draft = fixture()
    draft['request']['data'] = 'custom'
    assert use_document_contract(draft, protocol) == draft


def test_custom_schema_constraints_are_kept_and_invalid_schema_is_rejected():
    protocol, draft = fixture()
    protocol['metadata']['responseSchema']['properties']['data'] = {'type': 'object', 'required': ['enabled'],
        'properties': {'enabled': {'type': 'boolean'}}}
    corrected = use_document_contract(draft, protocol)
    result = compare_response(corrected, {'code': '000000', 'data': {}, 'time': 1})
    assert not result['passed'] and 'enabled' in result['message']
    corrected['responseContract']['schema'] = {'type': 'bogus'}
    with pytest.raises(CatalogError): _draft(corrected)


def test_simulator_uses_same_contract_and_reports_field_failure():
    from automation.generated_case_execution import simulate_generated_case
    protocol, draft = fixture()
    corrected = use_document_contract(draft, protocol)
    corrected.update(modelId='001', review={'status': 'confirmed'})
    catalog = _bound_document('mqtt')
    catalog['catalog']['published'] = [protocol]
    catalog['catalog']['bindings'][0]['supportedFeatures'] = {'getConfig': 'supported'}
    def simulate(payload):
        return simulate_generated_case(catalog, {'drafts': [corrected]}, model_id='001', case_id=corrected['caseId'],
            runtime_context={'uuid': 'offline'}, mock_reply=payload)
    assert simulate({'code': '000000', 'data': {'sys': {}}, 'time': 42})['passed']
    result = simulate({'code': '000000', 'data': [], 'time': 42})
    assert not result['passed'] and 'data' in result['reason']


def test_generation_service_creates_contract_cases_instead_of_fixed_samples():
    from automation.generated_case_draft_service import operate, empty_document
    protocol, _ = fixture()
    catalog = _bound_document('mqtt')
    catalog['catalog']['published'] = [protocol]
    reference = {key: protocol[key] for key in ('transport', 'adapterId', 'version')}
    document, response = operate(empty_document(), 'generate', {'revision': 0, 'modelId': '001', 'reference': reference}, protocol_document=catalog)
    case = response['drafts'][0]
    assert case['expectedResponse'] == {'code': '000000'} and case['responseContract']['schema']['required'] == ['code', 'data', 'time']
    assert case['responseExample']['time'] == 1701061767
    assert document['drafts'][0]['request']['uuid'] == '{{uuid}}'
