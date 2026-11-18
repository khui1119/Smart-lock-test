"""Revision-scoped read models for management lists; never used to authorize execution."""
from __future__ import annotations

from collections import Counter, OrderedDict
from copy import deepcopy
from functools import cached_property
import json
import re
import threading

from automation.catalog_recycle import is_deleted
from automation.device_profiles import DeviceProfileCatalog
from automation.device_profile_service import device_profile_catalog_payload, effective_profile_protocol_types
from automation.protocol_catalog import ProtocolCatalog, CatalogError
from automation.protocol_catalog_service import _BUILTIN_PROTOCOLS, empty_document

_BUILTIN_MODELS = {'mqtt': {'001', '002'}, 'ble': {'001', '002', 'K004', '004_FP'}}


def pick(value, keys):
    return {key: value[key] for key in keys.split() if key in value}


def page_rows(rows, query):
    try:
        size = min(100, max(1, int(query.get('pageSize', 20))))
        page = max(1, int(query.get('page', 1)))
    except (TypeError, ValueError):
        raise ValueError('页码和每页条数必须是整数') from None
    pages = max(1, (len(rows) + size - 1) // size)
    page = min(page, pages)
    return {'items': rows[(page - 1) * size:page * size], 'total': len(rows),
            'page': page, 'pageSize': size, 'pages': pages}


def heading(value):
    return re.sub(r'^\s*(?:第[一二三四五六七八九十百零〇两0-9]+[章节篇部]\s*|[一二三四五六七八九十百零〇两]+[、.．：:]\s*|\d+(?:\.\d+)*(?:[、.．：:]\s*|\s+))', '', str(value)).strip()


def feature_category(feature):
    return ' / '.join(filter(None, map(heading, feature.get('categoryPath', [])))) or feature.get('category', '')


def dedicated_category(raw):
    text = ' '.join(str(raw.get(k, '')) for k in ('featureId', 'cmd', 'command', 'title'))
    text += ' ' + str((raw.get('request') or {}).get('cmd', ''))
    for pattern, category in [(r'设备升级|固件.*升级|远程升级|upgradeFirmware|firmwareUpgrade', '设备升级'),
                              (r'远程控制|\bcontrol\b', '远程控制'), (r'配置查询|getConfig', '配置查询'),
                              (r'配置修改|配置设置|setConfig', '配置修改')]:
        if re.search(pattern, text, re.I):
            return category
    return ''


def outcome(raw):
    return '异常测试' if raw.get('allowInvalid') or raw.get('expectedStatus') == 'failure' or raw.get('generation', {}).get('kind') == 'negative' else '待明确预期' if raw.get('expectedStatus') == 'unknown' else '正常测试'


def display_category(raw, documented=''):
    dedicated = dedicated_category(raw)
    if dedicated or documented:
        return dedicated or documented
    category = str(raw.get('category') or '')
    text = f"{category} {raw.get('title', '')} {raw.get('id', '')}"
    if re.search('配置设置|配置修改', category):
        return '配置修改'
    if '配置查询' in category:
        return '配置查询'
    if re.search(r'权限|密码|白名单|指纹|卡片|permission|credential', text, re.I):
        return '权限管理'
    if category and category not in ('未分类', '待分类', '自定义协议'):
        return category
    if re.search('配置|getconfig|config', text, re.I):
        if re.search('查询|读取|获取|回查|read|query', text, re.I):
            return '配置查询'
        if re.search('修改|设置|写入|write|set', text, re.I):
            return '配置修改'
    if re.search('开锁|关锁|重启|控制|control|unlock|lock', text, re.I):
        return '远程控制'
    if re.search('升级|固件|firmware|upgrade', text, re.I):
        return '固件升级'
    return '其他'


def natural(value):
    return tuple((0, int(part)) if part.isdigit() else (1, part.casefold()) for part in re.split(r'(\d+)', str(value)))


def case_order(row):
    categories = ['配置查询', '配置修改', '人员管理类接口', '凭证管理接口', '权限管理', '权限管理接口', '密钥管理接口', '识别记录', '设备升级', '远程控制']
    raw = row['raw']
    feature = raw.get('featureId') or raw.get('cmd') or raw.get('command') or row['title'].split(' · ')[0]
    action = re.match(r'^(insert|add|create|get|query|read|modify|update|del|delete|clear)(?=[A-Z._-])', str(feature))
    crud = {'insert': 0, 'add': 0, 'create': 0, 'get': 1, 'query': 1, 'read': 1, 'modify': 2, 'update': 2, 'del': 3, 'delete': 3, 'clear': 4}
    data = raw.get('request', {}).get('data', raw.get('data', ''))
    if isinstance(data, dict) and 'command' in data:
        data = data['command']
    category = row['displayCategory']
    return (categories.index(category) if category in categories else len(categories), natural(category),
            ['正常测试', '异常测试', '待明确预期'].index(outcome(raw)), crud.get(action[1], 5) if action else 5,
            natural(feature), natural(json.dumps(data, ensure_ascii=False)), natural(row['title']), natural(row['id']))


class ManagementIndex:
    def __init__(self, documents):
        self.documents = documents
        self.protocol = documents.get('protocol-catalog') or empty_document()
        self.catalog = self.protocol['catalog']
        self.generated = documents.get('generated-case-drafts') or {'revision': 0, 'drafts': []}
        self.profile_catalog = DeviceProfileCatalog.from_document(documents['profiles'])
        self.profiles = {p.model_id: p for p in self.profile_catalog.list_published()}
        self._cases = {}
        self._features = {}

    @cached_property
    def profile_payload(self):
        return device_profile_catalog_payload(self.profile_catalog, self.protocol)

    @cached_property
    def parsed_catalog(self):
        return ProtocolCatalog.from_dict(self.catalog)

    def context(self, editor=False):
        # Navigation uses names/status only. Capability maps remain for the existing execution UI.
        profiles = []
        for profile in self.profile_payload['profiles']:
            item = pick(profile, 'profileId modelId displayName profileVersion lifecycleStatus protocolTypes effectiveProtocolTypes capabilities manufacturerIds deviceAliases mqttFirmwareTargets')
            item['templateSnapshot'] = pick(profile.get('templateSnapshot', {}), 'templateId templateVersion')
            profiles.append(item)
        catalog = {key: self.catalog.get(key, []) for key in ('protocolTypes', 'bindings')}
        catalog['recycleBin'] = [pick(row, 'modelId kind transport permanent')
                                 for row in self.catalog.get('recycleBin', []) if row['kind'] == 'protocol']
        catalog['published'] = [self.protocol_summary('published', item, editor) for item in self.catalog.get('published', [])]
        catalog['drafts'] = [self.protocol_summary('draft', item) for item in self.catalog.get('drafts', [])]
        from automation.builtin_protocol_reuse import builtin_choices
        return {'ok': True, 'revision': self.protocol['revision'], 'catalog': catalog,
                'builtins': list(_BUILTIN_PROTOCOLS), 'profiles': profiles,
                'builtinChoices': builtin_choices(self.protocol, self.profiles, _BUILTIN_PROTOCOLS) if editor else [],
                'templates': self.profile_payload['templates'] if editor else [], 'capabilityCatalog': self.profile_payload['capabilityCatalog']}

    @staticmethod
    def protocol_summary(kind, item, features=False):
        result = pick(item, 'draftId targetModelId adapterId protocolId transport version revisionId sourceReference status')
        if kind == 'draft':
            result['fields'] = pick(item.get('fields', {}), 'adapterId transport displayName version featureEditBase featureEditIds')
        else:
            result['metadata'] = pick(item.get('metadata', {}), 'displayName')
            if features:
                result['metadata']['features'] = [pick(f, 'id label name categoryPath') if isinstance(f, dict) else f for f in item.get('metadata', {}).get('features', [])]
        return result

    def protocol_entries(self, q):
        model = q.get('modelId', '')
        shared = q.get('shared') == 'true'
        bindings = self.catalog.get('bindings', [])
        refs = [b['reference'] for b in bindings if shared or b.get('modelId') == model]
        entries = []
        profile = self.profiles.get(model)
        if not shared and profile and profile.template_snapshot.template_id != 'BLANK_PROFILE':
            bound_types = {ref['transport'] for ref in refs}
            entries.extend({'kind': 'builtin', 'item': item} for item in _BUILTIN_PROTOCOLS
                           if model in _BUILTIN_MODELS[item['transport']] and item['transport'] not in bound_types
                           and not is_deleted(self.protocol, model, 'feature', item['transport'])
                           and item['transport'] in effective_profile_protocol_types(profile, self.protocol))
        for item in self.catalog.get('drafts', []):
            if item.get('fields', {}).get('featureEditBase') or item.get('sourceReference', '').startswith('feature-edit:'):
                continue
            target = item.get('targetModelId', '')
            if is_deleted(self.protocol, target) or is_deleted(self.protocol, '', 'draft', '', item['draftId']):
                continue
            if (shared and target not in self.profiles) or (not shared and target == model):
                entries.append({'kind': 'draft', 'item': self.protocol_summary('draft', item)})
        for item in self.catalog.get('published', []):
            bound = any(all(ref.get(k) == item.get(k) for k in ('adapterId', 'transport', 'version')) for ref in refs)
            if bound != shared:
                entries.append({'kind': 'published', 'item': self.protocol_summary('published', item)})
        def name(entry):
            item = entry['item']; fields = item.get('fields', item.get('metadata', {}))
            title = fields.get('displayName') or item.get('displayName') or item.get('adapterId', '未命名协议')
            return re.sub(r'\s*(?:(?:mqtt|ble)\s*)?协议\s*$', '', title, flags=re.I).strip()
        def transport(entry):
            return entry['item'].get('transport') or entry['item'].get('fields', {}).get('transport', '')
        entries = [e for e in entries if q.get('transport', 'all') in ('', 'all', transport(e))]
        names = sorted({name(e) for e in entries}, key=natural)
        text = q.get('q', '').casefold().strip()
        entries = [e for e in entries if q.get('name', 'all') in ('', 'all', name(e)) and (not text or text in f"{name(e)} {e['item'].get('sourceReference', '')} {transport(e)}".casefold())]
        return {'ok': True, **page_rows(entries, q), 'names': names, 'revision': self.protocol['revision']}

    def protocol_detail(self, q):
        kind = q.get('kind')
        for item in self.catalog.get('drafts' if kind == 'draft' else 'published', []):
            matches = item.get('draftId') == q.get('draftId') if kind == 'draft' else all(item.get(k) == q.get(k) for k in ('adapterId', 'transport', 'version'))
            if matches:
                return {'ok': True, 'revision': self.protocol['revision'], 'item': item}
        raise ValueError('协议已删除或不存在，请刷新列表')

    def features(self, q):
        model, transport = q.get('modelId', ''), q.get('transport', '')
        key = (model, transport)
        if key not in self._features:
            profile = next((p for p in self.profile_payload['profiles'] if p['modelId'] == model and p['lifecycleStatus'] == 'published'), None)
            binding = next((b for b in self.catalog.get('bindings', []) if b['modelId'] == model and b['reference']['transport'] == transport), None)
            definitions = {c['id']: c for c in self.profile_payload['capabilityCatalog']['capabilities']}
            groups = {c['id']: c['label'] for c in self.profile_payload['capabilityCatalog']['groups']}
            protocol = next((p for p in self.catalog.get('published', []) if binding and all(p[k] == binding['reference'][k] for k in ('adapterId', 'transport', 'version'))), None)
            rows = []
            if profile and not is_deleted(self.protocol, model):
                if protocol:
                    source = protocol.get('metadata', {}).get('features', [])
                elif profile.get('templateSnapshot', {}).get('templateId') != 'BLANK_PROFILE' and model in _BUILTIN_MODELS.get(transport, set()):
                    source = [definitions.get(k, {'id': k}) for k in profile['capabilities']]
                else:
                    source = []
                for feature in source:
                    feature = {'id': feature} if isinstance(feature, str) else feature
                    fid = feature['id']
                    if not protocol and feature.get('scope', 'shared') not in ('shared', transport):
                        continue
                    status = binding.get('supportedFeatures', {}).get(fid, 'supported') if protocol else profile['capabilities'].get(fid, 'unknown')
                    if status == 'unsupported' or is_deleted(self.protocol, model, 'feature', transport, fid):
                        continue
                    base = {'kind': 'published' if protocol else 'builtin', 'modelId': model, 'transport': transport,
                            'adapterId': protocol['adapterId'] if protocol else 'overseas-lock-' + transport,
                            'version': protocol['version'] if protocol else 'legacy'}
                    selection = next((s for s in self.catalog.get('featureSelections', []) if s.get('base') == base and s.get('featureId') == fid), {})
                    release = next((r for r in self.catalog.get('featureReleases', []) if r.get('revisionId') == selection.get('revisionId') and r.get('featureId') == fid and r.get('base') == base), {})
                    active = release.get('definition', {})
                    pending = next((d for d in self.catalog.get('drafts', []) if d.get('fields', {}).get('featureEditBase') == base and fid in d['fields'].get('featureEditIds', [])), {})
                    pending_definition = pending.get('fields', {}).get('featureDefinitions', {}).get(fid, {})
                    group = feature.get('groupId') or definitions.get(fid, {}).get('groupId')
                    category = feature_category(feature)
                    if not category:
                        category = ('配置查询' if re.search(r'\.read|\.query|read|query', fid, re.I) else '配置修改') if group == 'configuration' else {'credentials': '权限', 'events': '事件', 'access_records': '通行记录'}.get(group) or groups.get(group) or '其他'
                    rows.append({'id': fid, **base, 'label': active.get('featureLabel') or feature.get('label') or feature.get('name') or fid,
                                 'source': protocol.get('metadata', {}).get('displayName') or protocol['adapterId'] if protocol else '内置协议功能',
                                 'status': pending_definition.get('supportStatus') or status, 'isPending': bool(pending),
                                 'category': category, 'operationLabels': [o.get('label') or o.get('id') for o in active.get('operationVariants', [])]})
            order = {'配置查询': 0, '配置修改': 1, '权限': 2}
            rows.sort(key=lambda row: order.get(row['category'], 3))
            self._features[key] = rows
        text = q.get('q', '').strip().casefold()
        rows = [r for r in self._features[key] if not text or text in ' '.join(str(r.get(k, '')) for k in ('id', 'label', 'source', 'transport', 'category', 'operationLabels')).casefold()]
        return {'ok': True, **page_rows(rows, q), 'revision': self.protocol['revision']}

    def case_rows(self, model, transport):
        key = (model, transport)
        if key in self._cases:
            return self._cases[key]
        from automation.generated_case_draft_service import _draft, _validate_review
        from automation.linked_case_review import review_state
        from automation.cases import COMMAND_PRESETS, BLE_PRESETS
        from automation.case_definitions import list_cases, list_ble_cases
        from automation.feature_execution import decorate_cases
        model = '' if model == '__unassigned__' else model
        rows = []
        drafts = [review_state(_draft(d), self.protocol, self.profiles) for d in self.generated.get('drafts', []) if d.get('modelId', '') == model and d.get('transport') == transport
                  and not is_deleted(self.protocol, model, 'case', transport, d['caseId'])
                  and not is_deleted(self.protocol, model, 'case', transport, d.get('sourceCaseId'))]
        builtin = []
        if model and (transport == 'ble' or (transport == 'mqtt' and model in ('001', '002'))):
            source = list_ble_cases(model) if transport == 'ble' else list_cases()
            _, builtin = decorate_cases(self.protocol, model, transport, BLE_PRESETS if transport == 'ble' else COMMAND_PRESETS, source)
            builtin = [d for d in builtin if not d.get('supportedModels') or model in d['supportedModels']]
        section = self.documents.get('cases-' + transport, {})
        hidden = section.get('hiddenCaseIds', [])
        def hidden_case(case_id):
            return case_id in hidden or f'{model}::{case_id}' in hidden
        builtin_ids = {d['id'] for d in builtin}
        for raw in builtin:
            linked = next((d for d in drafts if d.get('sourceCaseId') == raw['id']), None)
            overridden = any(d.get('modelId') == model and d.get('transport') == transport and d.get('caseId') == raw['id'] for d in self.documents.get('builtin-case-overrides', {}).get('drafts', []))
            status = '需重新审核' if raw.get('needsProtocolReview') or (linked or {}).get('reviewRequired') else '已审核 · 离线模拟' if (linked or {}).get('review', {}).get('status') == 'confirmed' else '待审核关联草稿' if linked else '已隐藏' if hidden_case(raw['id']) else '已收录'
            if overridden and not linked and not raw.get('needsProtocolReview'):
                status = '待审核覆盖'
            rows.append({'id': raw['id'], 'kind': 'builtin', 'raw': raw, 'linkedDraft': linked, 'hasOverride': overridden, 'status': status, 'detail': f"{raw.get('cmd') or raw.get('command') or raw['id']} · 内置"})
        for raw in section.get('cases', []):
            if raw.get('modelId', '') == model:
                rows.append({'id': raw['id'], 'kind': 'custom', 'raw': raw, 'status': '已隐藏' if hidden_case(raw['id']) else '已收录', 'detail': f"{raw.get('cmd') or raw.get('command') or '单条'} · 手动"})
        for raw in drafts:
            if raw.get('sourceCaseId') in builtin_ids:
                continue
            reason = ''
            try:
                _validate_review(raw, self.protocol, self.profiles, catalog=self.parsed_catalog)
            except CatalogError as exc:
                reason = str(exc)
            bucket = 'reviewed' if raw.get('review', {}).get('status') == 'confirmed' and not raw.get('reviewRequired') else 'pending' if reason else 'ready'
            rows.append({'id': raw['caseId'], 'kind': 'generated', 'raw': raw, 'reviewReason': reason, 'reviewBucket': bucket,
                         'status': '需重新审核' if raw.get('reviewRequired') else {'reviewed': '已审核', 'pending': '待补充 · 查看原因', 'ready': '完整 · 可批量审核'}[bucket],
                         'detail': f"{raw.get('adapterId', '待确认协议')} · {raw.get('protocolVersion', '未知版本')}"})
        visible = []
        for row in rows:
            raw = row['raw']
            if is_deleted(self.protocol, model, 'case', transport, row['id']):
                continue
            row['title'] = raw.get('title') or row['id']
            row['category'] = raw.get('category') or '其他'
            documented = ''
            if row['kind'] == 'generated':
                protocol = next((p for p in self.catalog.get('published', []) if p.get('adapterId') == raw.get('adapterId') and p.get('transport') == transport and p.get('version') == raw.get('protocolVersion')), {})
                features = protocol.get('metadata', {}).get('features', [])
                feature = next((f for f in features if isinstance(f, dict) and f.get('id') == raw.get('featureId')), {})
                if not feature:
                    matches = [f for f in features if isinstance(f, dict) and raw.get('request', {}).get('cmd') and raw['request']['cmd'] in (f.get('id'), f.get('command'))]
                    feature = matches[0] if len(matches) == 1 else {}
                documented = feature_category(feature)
            row['displayCategory'] = display_category(raw, documented)
            visible.append(row)
        visible.sort(key=case_order)
        self._cases[key] = visible
        return visible

    def cases(self, q, selection=False):
        rows = self.case_rows(q.get('modelId', ''), q.get('transport', 'mqtt'))
        text = q.get('q', '').strip().casefold()
        rows = [row for row in rows if (not text or text in f"{row['title']} {row['detail']} {row['id']} {row['displayCategory']}".casefold())
                and q.get('review', 'all') in ('all', row.get('reviewBucket'))]
        counts = Counter(row.get('reviewBucket') for row in rows)
        reasons = Counter(reason for row in rows if row.get('reviewBucket') == 'pending' for reason in set(row['raw'].get('reviewRequirements') or [row.get('reviewReason') or '缺少完整输入或可判定的预期回复']))
        result = {'ok': True, 'revision': self.generated['revision'], 'reviewSummary': {key: counts[key] for key in ('ready', 'pending', 'reviewed')}, 'pendingReasons': dict(reasons)}
        if selection:
            return {**result, 'caseIds': [row['id'] for row in rows if row.get('reviewBucket') == 'ready']}
        page = page_rows(rows, q)
        result.update(page)
        result['items'] = []
        for row in page['items']:
            summary = {k: v for k, v in row.items() if k not in ('raw', 'linkedDraft')}
            raw = row['raw']
            summary['raw'] = pick(raw, 'featureId cmd command allowInvalid expectedStatus dangerous reviewRequirements')
            summary['outcome'] = outcome(raw)
            default = raw.get('dangerous')
            if not isinstance(default, bool):
                default = bool(re.match(r'^clear[A-Z]', str(raw.get('featureId') or raw.get('cmd', '')))) or dedicated_category(raw) in ('设备升级', '远程控制') or bool(re.search('清空权限|删除权限', raw.get('title', '')))
            summary['raw']['dangerous'] = default
            result['items'].append(summary)
        flags = self.generated.get('dangerousCases', {})
        result['dangerousCases'] = {k: v for k, v in flags.items() if json.loads(k)[:2] == [q.get('modelId', ''), q.get('transport', 'mqtt')]}
        return result

    def dispatch(self, action, q):
        if action == 'navigation':
            result = self.context()
            return {**pick(result, 'ok revision catalog builtins'), 'profiles': [pick(p, 'profileId modelId displayName profileVersion lifecycleStatus effectiveProtocolTypes protocolTypes') for p in result['profiles']]}
        if action in ('recycle', 'recycle-state'):
            keys = 'id modelId kind transport itemId label deletedAt permanent' if action == 'recycle' else 'modelId kind transport itemId'
            return {'ok': True, 'revision': self.protocol['revision'], 'catalog': {
                'recycleBin': [pick(item, keys) for item in self.catalog.get('recycleBin', [])],
                'bindings': self.catalog.get('bindings', []),
                'published': [self.protocol_summary('published', p, True) for p in self.catalog.get('published', [])]}}
        if action in ('context', 'editor-context'):
            return self.context(action == 'editor-context')
        if action == 'protocols':
            return self.protocol_entries(q)
        if action == 'protocol':
            return self.protocol_detail(q)
        if action == 'profile':
            profiles = [p for p in self.profile_payload['profiles'] if p['modelId'] == q.get('modelId')]
            if not profiles:
                raise ValueError('型号已删除或不存在，请刷新列表')
            return {'ok': True, 'profiles': profiles}
        if action in ('cases', 'case-selection'):
            return self.cases(q, action == 'case-selection')
        if action == 'case':
            row = next((r for r in self.case_rows(q.get('modelId', ''), q.get('transport', 'mqtt')) if r['id'] == q.get('caseId') and r['kind'] == q.get('kind', 'generated')), None)
            if row is None:
                raise ValueError('用例已删除或不存在，请刷新列表')
            result = {'ok': True, 'revision': self.generated['revision'], 'item': row, 'drafts': [row['raw']] if row['kind'] == 'generated' else []}
            if row['kind'] == 'generated' and row['raw'].get('transport') == 'mqtt' and row['raw'].get('caseType') == 'single':
                from automation.imported_case_closure import closure_preview
                result['executionPreview'] = closure_preview(row['raw'], self.protocol, self.generated)
            return result
        if action == 'case-state':
            return {'ok': True, 'revision': self.generated['revision'], 'dangerousCases': self.generated.get('dangerousCases', {})}
        if action == 'features':
            return self.features(q)
        raise ValueError('管理查询不存在')


def compact_protocol_response(response, body):
    if body.get('responseMode') != 'compact' or 'catalog' not in response:
        return response
    catalog = response['catalog']
    selected = response.get('draftId') or body.get('draftId')
    return {**response, 'catalog': {
        'published': [ManagementIndex.protocol_summary('published', p) for p in catalog.get('published', [])],
        'drafts': [d if d.get('draftId') == selected else ManagementIndex.protocol_summary('draft', d) for d in catalog.get('drafts', [])],
        'bindings': catalog.get('bindings', []), 'protocolTypes': catalog.get('protocolTypes', []),
    }}


class ManagementCache:
    """Bounded per-owner cache, keyed by all source versions, including shared catalogs."""
    def __init__(self):
        self.entries = OrderedDict()

    def query(self, owner, version, loader, action, query):
        entry = self.entries.get(owner)
        if entry is None or entry[0] != version:
            entry = (version, ManagementIndex(loader()))
            self.entries[owner] = entry
        self.entries.move_to_end(owner)
        while len(self.entries) > 8:
            self.entries.popitem(last=False)
        return deepcopy(entry[1].dispatch(action, query))


_LOCAL_CACHE = ManagementCache()
_LOCAL_LOCK = threading.RLock()


def local_query(action, query):
    from automation.runtime_paths import data_path
    from automation.device_profiles import load_device_profile_catalog
    from automation.protocol_catalog_service import CATALOG_PATH
    from automation.generated_case_draft_service import DRAFT_PATH
    from automation.custom_case_catalog import CATALOG_PATH as CUSTOM_PATH
    paths = [data_path('profiles', 'device_profiles.json'), CATALOG_PATH, DRAFT_PATH, CUSTOM_PATH, data_path('config', 'builtin_case_overrides.json')]
    def read(path, default):
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default
    def load():
        custom = read(CUSTOM_PATH, {})
        return {'profiles': load_device_profile_catalog(strict=True).to_dict(),
                'protocol-catalog': read(CATALOG_PATH, empty_document()), 'generated-case-drafts': read(DRAFT_PATH, None),
                'builtin-case-overrides': read(paths[-1], {}),
                'cases-mqtt': custom.get('mqtt', {}), 'cases-ble': custom.get('ble', {})}
    with _LOCAL_LOCK:
        version = tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size) if path.exists() else (str(path), None) for path in paths)
        return _LOCAL_CACHE.query('local', version, load, action, query)
