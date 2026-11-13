from copy import deepcopy
import pytest
from automation.imported_crud import crud_links, linked_data
from automation.imported_mqtt_execution import run_case
from test_imported_case_closure import fixture


def context(model='OtherModel', resource='User'):
    request, document, drafts, profiles = fixture(resource, 'insert')
    create, query = drafts['drafts']
    create['request']['data'][0]['name'] = 'original'
    for action in ('modify', 'del', 'clear'):
        row = deepcopy(create)
        row.update(caseId=create['caseId'] + '.' + action, featureId=action + resource, title=action)
        row['request']['cmd'] = action + resource
        row['request']['data'] = ([{resource.lower() + 'Id': 'different-sample', 'name': 'changed'}] if action == 'modify'
                                  else ['different-sample'] if action == 'del' else None)
        drafts['drafts'].append(row)
    for row in drafts['drafts']:
        row['modelId'] = model
    request.update(modelId=model, crudRunId='a' * 32)
    document['catalog']['bindings'][0]['modelId'] = model
    published = document['catalog']['published'][0]
    published['metadata']['features'] = [{'id': row['featureId'], 'command': row['featureId'], 'interfaceType': '指令'} for row in drafts['drafts']]
    published['examples'] = [deepcopy(row) for row in drafts['drafts']]
    return request, document, drafts, profiles


@pytest.mark.parametrize('resource', ['User', 'Key', 'Permission'])
def test_shared_crud_runs_add_query_modify_delete_then_reseed_clear(resource):
    request, document, drafts, profiles = context(resource=resource)
    state, calls = {}, []
    identity = resource.lower() + 'Id'
    def execute(body, message, topic):
        payload = deepcopy(message.payload)
        calls.append(payload)
        command, data = payload['cmd'], payload['data']
        if command.startswith('get'):
            rows = [state[data[identity]]] if data[identity] in state else []
            reply = {'code': '000000', 'data': {'content': deepcopy(rows), 'total': len(rows)}}
        else:
            if command.startswith(('insert', 'modify')):
                for row in data: state[row[identity]] = deepcopy(row)
            elif command.startswith('del'):
                for ident in data: state.pop(ident, None)
            else: state.clear()
            reply = {'code': '000000'}
        return {'ok': True, 'primaryReply': {'payload': reply}, 'published': {'payload': payload}, 'elapsedMs': 1}
    for draft in drafts['drafts']:
        result = run_case({**request, 'caseId': draft['caseId']}, document, drafts, profiles, execute)
        assert result['generatedVerdict']['passed'], result
    mutations = [c for c in calls if not c['cmd'].startswith('get')]
    assert [c['cmd'] for c in mutations] == ['insert' + resource, 'modify' + resource, 'del' + resource, 'insert' + resource, 'clear' + resource]
    ident = mutations[0]['data'][0][identity]
    assert ident != 'test-object'
    assert mutations[1]['data'][0][identity] == mutations[2]['data'][0] == mutations[3]['data'][0][identity] == ident
    assert not state


def test_links_do_not_cross_model_revision_or_include_negative_cases():
    _, document, drafts, _ = context()
    copy = deepcopy(drafts['drafts'][1]); copy['modelId'] = 'another'; drafts['drafts'].append(copy)
    negative = deepcopy(drafts['drafts'][2]); negative.update(caseId='negative', expectedStatus='failure'); drafts['drafts'].append(negative)
    links = crud_links(document, drafts)
    assert ('another', copy['caseId']) not in links
    assert ('OtherModel', 'negative') not in links
    rows = drafts['drafts']
    assert links[('OtherModel', rows[2]['caseId'])]['dependencies'] == [rows[1]['caseId']]
    assert links[('OtherModel', rows[3]['caseId'])]['dependencies'] == [rows[2]['caseId']]


def test_linked_requests_revalidate_creator_review_before_sending():
    request, document, drafts, profiles = context()
    drafts['drafts'][0].pop('review')
    with pytest.raises(ValueError, match='审核'):
        run_case({**request, 'caseId': drafts['drafts'][2]['caseId']}, document, drafts, profiles,
                 lambda *args: pytest.fail('must not send'))


def test_duplicate_sample_ids_get_distinct_stable_batch_ids():
    _, document, drafts, _ = context()
    creator = drafts['drafts'][0]
    creator['request']['data'] *= 2
    link = crud_links(document, drafts)[('OtherModel', creator['caseId'])]
    first, _ = linked_data(creator, link, creator, 'a' * 32)
    second, _ = linked_data(creator, link, creator, 'b' * 32)
    assert len({row['userId'] for row in first + second}) == 4
    assert first == linked_data(creator, link, creator, 'a' * 32)[0]


def test_clear_does_not_send_when_recreation_fails():
    request, document, drafts, profiles = context()
    calls = []
    def execute(body, message, topic):
        calls.append(message.payload['cmd'])
        return {'ok': True, 'primaryReply': {'payload': {'code': '000000', 'data': {'content': [], 'total': 0}}}}
    result = run_case({**request, 'caseId': drafts['drafts'][-1]['caseId']}, document, drafts, profiles, execute)
    assert not result['generatedVerdict']['passed']
    assert 'clearUser' not in calls
    assert 'insertUser' in calls


def test_child_uses_parent_test_id_and_parent_cleanup_waits_for_selected_child_cleanup():
    request, document, drafts, profiles = context()
    _, child_document, children, _ = context(resource='Key')
    for row in children['drafts']:
        row['caseId'] += '.key'
        row['protocolRevisionId'] = drafts['drafts'][0]['protocolRevisionId']
        data = row['request'].get('data')
        if isinstance(data, list) and data and isinstance(data[0], dict):
            data[0]['userId'] = 'test-object'
    drafts['drafts'].extend(children['drafts'])
    published = document['catalog']['published'][0]
    child = child_document['catalog']['published'][0]
    published['metadata']['features'].extend(child['metadata']['features'])
    published['metadata']['mqttDetails']['requestParameters'].extend(child['metadata']['mqttDetails']['requestParameters'])
    published['examples'].extend(child['examples'])
    links = crud_links(document, drafts)
    creator, child_creator = drafts['drafts'][0], children['drafts'][0]
    assert creator['caseId'] in links[('OtherModel', child_creator['caseId'])]['dependencies']
    from automation.imported_mqtt_execution import prepare_case
    _, parent_message, _ = prepare_case(request, document, drafts, profiles)
    _, child_message, _ = prepare_case({**request, 'caseId': child_creator['caseId']}, document, drafts, profiles)
    assert child_message.payload['data'][0]['userId'] == parent_message.payload['data'][0]['userId']
    assert children['drafts'][-1]['caseId'] in links[('OtherModel', drafts['drafts'][3]['caseId'])]['orderAfter']


def test_short_documented_string_ids_are_not_excluded():
    _, document, drafts, _ = context(resource='Permission')
    drafts['drafts'][0]['request']['data'][0]['permissionId'] = '6584132'
    assert len(crud_links(document, drafts)) == 5
