"""Exercise actual app request/preparation code with synthetic data only."""
import json
from pathlib import Path
import subprocess

from automation.cases import COMMAND_PRESETS
from mqtt_visual_runner import build_message

ROOT = Path(__file__).resolve().parents[1]


def node_json(source):
    result = subprocess.run(["node", "--input-type=module"], input=source, cwd=ROOT,
                            check=True, capture_output=True, text=True, encoding="utf-8")
    return json.loads(result.stdout)


def test_actual_mqtt_batch_requests_and_preparations_share_random_codes():
    source = r'''
import fs from 'node:fs';
import vm from 'node:vm';
import {createMqttTestPasswords, materializeMqttTestData} from './web/mqtt-test-passwords.mjs';
import {materializeImagePreset} from './web/test-images.mjs';
const presets = PRESETS;
const passwords = createMqttTestPasswords(presets);
const context = vm.createContext({
  state:{protocol:'mqtt',presets,testPasswords:passwords}, materializeMqttTestData, materializeImagePreset,
  cloneWithUuid:structuredClone, fields:{uuid:{value:'TEST01'},timeout:{value:5}},
  deviceProfileManager:{selectedMqttProfile:()=>({modelId:'002'})}, protocolMqttConnection:()=>({}),
});
const app = fs.readFileSync('web/app.js','utf8');
for(const name of ['buildRequest','buildPreparationRequests']) {
  const start = app.indexOf(`function ${name}(`);
  const rest = app.slice(start);
  const end = rest.slice(1).search(/\n(?:async )?function /);
  vm.runInContext(end < 0 ? rest : rest.slice(0,end+1),context);
}
context.buildAdHocRequest=(cmd,data,request)=>({...request,cmd,data});
const ids=['insertPermission.password','insertPermission.password.duplicate','getPermission.byCode',
  'getPermission.codeAndType','delPermission','delPermission.byType','delPermission.byCode',
  'delPermission.missingCode','delPermission.clearAll'];
const requests = ids.map(id=>context.buildRequest(id));
const preparations = ids.map((id,index)=>context.buildPreparationRequests({id},requests[index]));
presets.testImage={cmd:'insertKey',customCommand:true,expectedCode:'000000',data:{faceBase64:'{{base64}}'},customExpectedDataConfigured:true,customExpectedData:{faceBase64:'unchanged'}};
context.state.testImages={defaultName:'face.jpg',images:{'face.jpg':'/9j/'}};
const imageRequest=context.buildRequest('testImage');
console.log(JSON.stringify({passwords,requests,preparations,next:createMqttTestPasswords(presets),imageRequest,imageTemplate:presets.testImage}));
'''.replace("PRESETS", json.dumps(COMMAND_PRESETS))
    result = node_json(source)
    assert result['imageRequest']['data']['faceBase64'] == '/9j/'
    assert result['imageRequest']['customExpectedData']['faceBase64'] == 'unchanged'
    assert result['imageTemplate']['data']['faceBase64'] == '{{base64}}'
    assert build_message(result['imageRequest']).payload['data']['faceBase64'] == '/9j/'
    passwords = result["passwords"]
    assert len(set(passwords.values())) == len(passwords)
    assert all(len(value) == 6 and value.isdigit() and value[0] != "0" for value in passwords.values())
    assert passwords != result["next"]
    requests = {request["caseId"]: request for request in result["requests"]}
    primary = requests["insertPermission.password"]["data"]["code"]
    for case_id in ["insertPermission.password.duplicate", "getPermission.byCode", "getPermission.codeAndType", "delPermission"]:
        assert requests[case_id]["data"]["code"] == primary
    for request, preparations in zip(result["requests"], result["preparations"]):
        # Python wire builder must use the materialized data, not the catalog default.
        message = build_message(request)
        assert message.payload["data"] == request["data"]
        for step in preparations:
            code = step["request"]["data"]["code"]
            assert code in passwords.values()
            assert step["confirmation"]["request"]["data"]["code"] == code
            assert step["confirmation"]["expected"]["codes"] == [code]
            if request["caseId"] == "delPermission.byCode":
                assert code == request["data"]["code"]


def test_mqtt_custom_and_other_types_and_invalid_fields_are_unchanged():
    result = node_json(r'''
import {createMqttTestPasswords,materializeMqttTestData} from './web/mqtt-test-passwords.mjs';
const normal={cmd:'insertPermission',data:{type:0,code:'133456'}};
const inputs=[{...normal,customCommand:true},{...normal,customWorkflow:true},
  {cmd:'insertPermission',data:{type:2,code:'133456'}},
  {cmd:'insertPermission',data:{type:99,code:'133456'}},
  {cmd:'insertPermission',data:{type:0,code:'bad'}},
  {cmd:'delPermission',data:'133456'},
  {cmd:'unrelated',data:{code:'133456'}}];
const passwords=createMqttTestPasswords({normal});
console.log(JSON.stringify({inputs,outputs:inputs.map(p=>materializeMqttTestData(p,passwords)),
  batch:materializeMqttTestData({cmd:'delPermission',data:[normal.data],expectedCode:'300007'},passwords),passwords}));
''')
    assert result["outputs"] == result["inputs"]
    assert result["batch"]["data"][0]["code"] == result["passwords"]["133456"]
    assert result["batch"]["expectedCode"] == "300007"


def test_random_generator_rejects_collisions_and_works_without_random_uuid():
    result = node_json(r'''
import {randomTestPasswords} from './web/test-passwords.mjs';
const values=[4294967295,0,0,1,2];
Object.defineProperty(globalThis,'crypto',{value:{getRandomValues:a=>{a[0]=values.shift();return a;}}});
const generated=randomTestPasswords(['a','b'],['100000']);
console.log(JSON.stringify(generated));
''')
    assert result == {"a": "100001", "b": "100002"}
