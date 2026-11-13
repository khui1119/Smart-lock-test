from copy import deepcopy
from types import SimpleNamespace
import json
import pytest

from automation.imported_mqtt_events import prepare_events, handle_event, event_definition
from automation.imported_mqtt_execution import prepare_case
from automation.generated_case_draft_service import operate, empty_document
from test_imported_mqtt_execution import context


def event_context(ack=True):
    request, document, drafts, profiles = context()
    draft = drafts['drafts'][0]
    draft.update(featureId='getConfig', direction='event', request={'uuid':'sample','serialNo':'sample'},
        eventContract={'schema':{'type':'object','required':['uuid','serialNo','data'], 'properties':{
            'uuid':{'type':'string'},'serialNo':{'type':'string'},'data':{'type':'object','required':['value'],'properties':{'value':{'type':'integer'}}}}},
            'ackRequired':ack}, expectedResponse={'uuid':'{{uuid}}','serialNo':'{{serialNo}}','time':'{{time}}','code':'000000'} if ack else {},
        requestTopic='event/read', responseTopic='event/{#uuid}/reply' if ack else '')
    document['catalog']['published'][0]['metadata']['features']=[{'id':draft['featureId'],'interfaceType':'主动上报','label':'上报'}]
    request.update(eventCaseIds=[draft['caseId']],replyToEvents=True)
    return request, document, drafts, profiles


def message(value=42, **changes):
    return {'topic':'event/read','payload':{'uuid':'current-device','serialNo':'received-123','data':{'value':value}}, **changes}


def test_correlates_topic_device_and_dynamic_ack_without_copying_sample_values():
    args=event_context(); prepared=prepare_events(*args); sent=[]
    result=handle_event(message(),prepared,'current-device',True,lambda *a,**k:sent.append((a,k)),set())
    assert result['eventVerdict']['passed']
    body=json.loads(sent[0][0][1]); assert body['serialNo']=='received-123' and body['uuid']=='current-device'
    assert isinstance(body['time'],int) and sent[0][0][0]=='event/current-device/reply'
    assert sent[0][1]['retain'] is False
    with pytest.raises(ValueError,match='只能监听'):
        prepare_case(*args)


@pytest.mark.parametrize('change',[{'topic':'other'}, {'retained':True}, {'payload':{'uuid':'other','serialNo':'x'}}, {'payload':'bad json'}])
def test_unrelated_or_retained_messages_never_ack_or_pass(change):
    prepared=prepare_events(*event_context())
    assert handle_event(message(**change),prepared,'current-device',True,lambda *a,**k:pytest.fail('unexpected publish'),set()) is None


def test_invalid_schema_is_failure_and_repeats_are_deduplicated():
    prepared=prepare_events(*event_context()); seen=set()
    result=handle_event(message('wrong type'),prepared,'current-device',True,lambda *a,**k:pytest.fail('invalid event ACK'),seen)
    assert not result['eventVerdict']['passed'] and 'data.value' in result['eventVerdict']['message']
    assert handle_event(message('wrong type'),prepared,'current-device',True,None,seen) is None


def test_no_reply_and_listen_only_modes_never_publish():
    for ack,reply in [(False,True),(True,False)]:
        prepared=prepare_events(*event_context(ack))
        result=handle_event(message(),prepared,'current-device',reply,lambda *a,**k:pytest.fail('unexpected ACK'),set())
        assert result['eventVerdict']['passed'] and result['ack'] is None


def test_unreviewed_deleted_disabled_and_missing_reply_are_rejected():
    for fault in ['review','deleted','unsupported','reply']:
        args=event_context(); d=args[2]['drafts'][0]
        if fault=='review':d.pop('review')
        if fault=='deleted':args[1]['catalog'].setdefault('recycleBin',[]).append({'modelId':'001','kind':'case','transport':'mqtt','itemId':d['caseId']})
        if fault=='unsupported':args[1]['catalog']['bindings'][0]['supportedFeatures'][d['featureId']]='unsupported'
        if fault=='reply':d['expectedResponse']={}
        with pytest.raises(ValueError):prepare_events(*args)


def test_event_generation_review_without_reply_and_offline_simulation():
    from automation.generated_case_execution import simulate_generated_case
    from automation.case_generation_patterns import expand_case_drafts
    args=event_context(False); protocol=args[1]; published=protocol['catalog']['published'][0]; feature=published['metadata']['features'][0]
    feature.update(ackRequired=False,documentExamples={'request':[{'value':{'uuid':'device','serialNo':'s','data':{'value':1}}}],'response':[]})
    published['metadata'].update(requestSchema=args[2]['drafts'][0]['eventContract']['schema'],
        mqttDetails={'topics':{feature['id']+'.request':{'value':'event/read','status':'confirmed'}},'requestParameters':[]})
    published['examples']=[{'featureId':feature['id'],'request':{'uuid':'device','serialNo':'s','data':{'value':1}},'expectedResponse':{},'expectedStatus':'success'}]
    doc,result=operate(empty_document(),'generate',{'revision':0,'modelId':'001','reference':{k:published[k] for k in ('adapterId','transport','version')}},protocol_document=protocol)
    draft=next(d for d in doc['drafts'] if d.get('direction')=='event')
    assert draft['expectedResponse']=={} and not draft['reviewRequirements']
    assert expand_case_drafts(published,[draft])[0][0]['caseId']==draft['caseId']
    doc,result=operate(doc,'review',{'revision':doc['revision'],'modelId':'001','caseId':draft['caseId']},protocol_document=protocol,reviewer='offline')
    checked=simulate_generated_case(protocol,doc,model_id='001',case_id=draft['caseId'],mock_reply=message()['payload'])
    assert checked['passed'] and checked['sent'] is False


def test_live_session_subscribes_protocol_topics_and_rechecks_revision_before_ack(monkeypatch):
    from automation import mqtt_service
    class Client:
        def __init__(self,*a,**k): self.sent=[];self.subscriptions=[]
        def connect(self,*a,**k): self.on_connect(self,None,None,0)
        def subscribe(self,topics,**kwargs):self.subscriptions=topics
        def loop_start(self):pass
        def loop_stop(self):pass
        def disconnect(self):pass
        def publish(self,*a,**k):self.sent.append((a,k));return SimpleNamespace(rc=0)
    monkeypatch.setattr(mqtt_service,'import_paho',lambda:SimpleNamespace(Client=Client,CallbackAPIVersion=SimpleNamespace(VERSION2=2)))
    args=event_context();args[0]['broker']={'host':'offline'};args[2]['revision']=1
    original=deepcopy(args[1]); original_drafts=deepcopy(args[2]); current=[original,original_drafts,args[3]]
    started=mqtt_service.start_listen_session(args[0],context_provider=lambda:tuple(current))
    session=mqtt_service.LISTEN_SESSIONS[started['sessionId']]
    try:
        assert session.client.subscriptions==[('event/read',0)]
        current[1]={**original_drafts,'revision':2}
        raw=SimpleNamespace(topic='event/read',payload=json.dumps(message()['payload']).encode(),retain=False)
        session.on_message(session.client,None,raw)
        result=mqtt_service.poll_listen_session({'sessionId':session.session_id})
        assert not result['received'][0]['eventVerdict']['passed'] and not session.client.sent
    finally:mqtt_service.stop_listen_session({'sessionId':session.session_id})


def test_multi_topic_selection_and_ambiguous_same_topic():
    args=event_context(False);second=deepcopy(args[2]['drafts'][0]);second['caseId']+='-other';second['requestTopic']='event/other'
    args[2]['drafts'].append(second);args[0]['eventCaseIds'].append(second['caseId'])
    assert [d['listenTopic'] for d in prepare_events(*args)]==['event/read','event/other']
    second['requestTopic']='event/read'
    with pytest.raises(ValueError,match='分别监听'):prepare_events(*args)
