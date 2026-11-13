import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { caseMatchesModelProtocol, generatedAutomationCases } from './automation-case-scope.mjs';
import { evaluateCaseCapabilities } from './device-profile-domain.mjs';

const profile = {modelId:'VF105',profileVersion:'1',capabilities:{}};
const binding = {transport:'mqtt',adapterId:'vf',version:'1'};
const draft = {caseId:'d1',transport:'mqtt',modelId:'VF105',adapterId:'vf',protocolVersion:'1',featureId:'person',request:{cmd:'person'}};
const cases = generatedAutomationCases([draft,{...draft,modelId:'001'},{...draft,transport:'ble'}], 'mqtt', 'VF105',
  {published:[{...binding,metadata:{features:[{id:'person',categoryPath:['三、人员管理类接口']}]}}]});
assert.equal(cases.length,1);
assert.equal(cases[0].category,'人员管理类接口');
assert.equal(cases[0].defaultSelected,false);
const source = fs.readFileSync('web/device-profile-manager.mjs','utf8');
const context = vm.createContext({state:{protocol:'mqtt'}, currentExecutionProfile:()=>profile,
  currentProtocolBinding:()=>binding, caseMatchesModelProtocol, evaluateCaseCapabilities});
vm.runInContext(source.slice(source.indexOf('  function evaluateCase(item)'),source.indexOf('  function requireExecutionProfile()')),context);
assert.equal(context.evaluateCase({id:'builtin'}).status,'not-supported');
assert.equal(context.evaluateCase({id:'custom',custom:true,modelId:'001'}).status,'not-supported');
assert.equal(context.evaluateCase(cases[0]).status,'blocked');
assert.equal(context.evaluateCase(cases[0]).sendAllowed,false);
const reviewed = generatedAutomationCases([{...draft, caseType:'single', review:{status:'confirmed'},
  request:{cmd:'person',uuid:'{{uuid}}',serialNo:'{{serialNo}}'}, expectedResponse:{code:'000000'},
  requestTopic:'cmd/{uuid}',responseTopic:'reply',executionReason:''}], 'mqtt','VF105',{})[0];
context.protocolCatalog={catalog:{bindings:[{modelId:'VF105',reference:binding,supportedFeatures:{person:'supported'}}]}};
assert.equal(context.evaluateCase(reviewed).sendAllowed,true);
context.protocolCatalog.catalog.bindings[0].supportedFeatures.person='unsupported';
assert.equal(context.evaluateCase(reviewed).sendAllowed,false);
assert.equal(context.evaluateCase({...cases[0],protocolVersion:'old'}).status,'not-supported');
context.currentProtocolBinding=()=>null;
assert.equal(context.evaluateCase({id:'builtin'}).sendAllowed,true);
assert.equal(context.evaluateCase(cases[0]).status,'not-supported');
assert.equal(context.evaluateCase({id:'review',needsProtocolReview:true}).sendAllowed,false);
context.state.protocol='ble';
context.currentProtocolBinding=()=>({...binding,transport:'ble'});
assert.equal(context.evaluateCase({id:'builtin-ble'}).status,'not-supported');
assert.equal(context.evaluateCase({...cases[0],transport:'ble'}).sendAllowed,false);
console.log('Model ownership, protocol version and execution gates passed');
