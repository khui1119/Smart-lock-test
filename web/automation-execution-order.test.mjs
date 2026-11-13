import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {automationCaseOrder} from './management-categories.mjs';
import {resolveCaseExecutionPlan,CaseDependencyError} from './case-dependencies.mjs';
const cases=[
{id:'old',title:'配置查询 · data="sys"',category:'配置查询',runOrder:1},
{id:'new',title:'配置查询 · data="face"',category:'配置查询',runOrder:99999},
{id:'bad',title:'配置查询异常',category:'配置查询',allowInvalid:true,runOrder:0},
{id:'write',title:'配置修改',category:'配置修改'},
{id:'control.reset',title:'重置',category:'远程控制'},
];
const source=fs.readFileSync('web/app.js','utf8');
const code=source.slice(source.indexOf('function normalizeSelectedCaseIds('),source.indexOf('async function stopRun('));
const context=vm.createContext({automationCaseOrder,resolveCaseExecutionPlan,CaseDependencyError,state:{protocol:'mqtt',cases},MQTT_TERMINAL_CASE_ORDER:['control.reset'],activeSuite:()=>''});
vm.runInContext(code,context);
const shown=automationCaseOrder(cases,['control.reset']).map(c=>c.id);
assert.deepEqual(shown,['new','old','write','bad','control.reset']);
assert.deepEqual([...context.normalizeSelectedCaseIds(['control.reset','bad','write','old','new'])],shown);
cases.find(c=>c.id==='new').dependencies=['old'];
assert.deepEqual([...context.normalizeSelectedCaseIds(['new','write'])],['old','new','write']);
assert.deepEqual([...context.state.lastDependencyPlan.autoIncluded],['old']);
context.state.protocol='ble';
assert.deepEqual([...context.normalizeSelectedCaseIds(['bad','write'])],['write','bad']);
console.log('Display order, execution order, dependencies and terminal operations verified');
