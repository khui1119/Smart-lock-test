"""Remove a model's protocol data without deleting the model or shared definitions."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from uuid import uuid4

from automation.protocol_catalog import CatalogError, ProtocolReference


def reference_key(value):
    return tuple(value.get(key) for key in ('adapterId', 'transport', 'version'))


def cleanup_protocol_documents(documents, model_id, body, *, clear=False):
    if body.get('confirmed') is not True:
        raise CatalogError('请确认删除协议及其关联用例；此操作无法恢复')
    original = documents[(0, 'protocol-catalog')]
    catalog = original['catalog']
    transport = str(body.get('transport') or '')
    if transport not in {item['id'] for item in catalog['protocolTypes']}:
        raise CatalogError('请选择需要删除的协议类型')
    selected = body.get('reference') or {}
    references = {reference_key(row['reference']) for row in catalog['bindings']
                  if row['modelId'] == model_id and row['reference']['transport'] == transport}
    if not clear:
        if selected.get('kind') == 'builtin':
            from automation.protocol_catalog_service import _BUILTIN_PROTOCOLS
            if (not model_id or references or not any(item['protocolId'] == selected.get('adapterId')
                    and item['transport'] == transport for item in _BUILTIN_PROTOCOLS)):
                raise CatalogError('当前型号的内置协议已变化，请刷新')
            references = set()
        else:
            ref = ProtocolReference.from_dict(selected)
            if ref.transport != transport or ref.kind != 'published':
                raise CatalogError('删除目标的协议类型不匹配')
            key = reference_key(ref.to_dict())
            if not any(reference_key(item) == key for item in catalog['published']):
                raise CatalogError('协议已删除或不存在，请刷新')
            if model_id and key not in references:
                raise CatalogError('该协议未关联当前型号，请刷新')
            references = {key}
    elif not model_id:
        raise CatalogError('清空协议必须选择型号')
    result = deepcopy(documents)
    target = result[(0, 'protocol-catalog')]['catalog']
    def draft_matches(draft):
        fields = draft.get('fields', {})
        return draft.get('targetModelId', '') == model_id and (
            clear and fields.get('transport') == transport
            or reference_key(fields.get('featureEditBase') or fields) in references)
    for draft in catalog['drafts']:
        if draft_matches(draft):
            references.add(reference_key(draft.get('fields', {})))
    target['drafts'] = [row for row in target['drafts'] if not draft_matches(row)]
    target['bindings'] = [row for row in target['bindings']
                          if not (row['modelId'] == model_id and row['reference']['transport'] == transport)]
    for key in ('featureReleases', 'featureSelections'):
        if key in target:
            target[key] = [row for row in target[key] if not (
                row.get('base', {}).get('modelId') == model_id and row['base'].get('transport') == transport)]
    target['recycleBin'] = [row for row in target.get('recycleBin', []) if not (
        row['modelId'] == model_id and (row.get('transport') == transport or
        row['kind'] == 'draft' and draft_matches(row.get('draft', {}))))]
    if model_id:
        # Prevent the legacy built-in path from reappearing after the binding is removed.
        target['recycleBin'].append({'id': uuid4().hex, 'kind': 'protocol', 'modelId': model_id,
            'transport': transport, 'itemId': transport, 'label': transport.upper() + ' 协议',
            'deletedAt': datetime.now(timezone.utc).isoformat(), 'permanent': True})
    for (owner, name), document in result.items():
        if name in ('generated-case-drafts', 'builtin-case-overrides') and model_id:
            document['drafts'] = [row for row in document.get('drafts', []) if not (
                row.get('modelId') == model_id and row.get('transport') == transport)]
            for field in ('dangerousCases', 'configurationSupplements'):
                if field in document:
                    def belongs(identity):
                        try:
                            parts = json.loads(identity)
                        except (ValueError, TypeError):
                            return False
                        return isinstance(parts, list) and parts and parts[0] == model_id and (
                            len(parts) > 1 and (parts[1] == transport or any(
                                row['revisionId'] == parts[1] and (reference_key(row) in references
                                    or clear and row['transport'] == transport)
                                for row in catalog['published'])))
                    document[field] = {key: value for key, value in document[field].items() if not belongs(key)}
        if name == 'cases-' + transport and model_id:
            removed = {row['id'] for row in document.get('cases', []) if row.get('modelId') == model_id}
            document['cases'] = [row for row in document.get('cases', []) if row.get('modelId') != model_id]
            remaining = {row['id'] for row in document['cases']}
            document['hiddenCaseIds'] = [key for key in document.get('hiddenCaseIds', [])
                                         if key not in removed or key in remaining]
    protected = set()
    by_revision = {row['revisionId']: reference_key(row) for row in catalog['published']}
    def protect(value):
        if isinstance(value, dict):
            if all(key in value for key in ('adapterId', 'transport', 'version')):
                protected.add(reference_key(value))
            if isinstance(value.get('protocolRevisionId'), str) and value['protocolRevisionId'] in by_revision:
                protected.add(by_revision[value['protocolRevisionId']])
            for child in value.values():
                protect(child)
        elif isinstance(value, list):
            for child in value:
                protect(child)
    for key, document in result.items():
        if key == (0, 'protocol-catalog'):
            protect({key: value for key, value in target.items() if key != 'published'})
        else:
            protect(document)
    if not model_id and references & protected:
        raise CatalogError('协议仍被其他型号或用例使用，请先从对应型号删除关联')
    target['published'] = [row for row in target['published']
                           if reference_key(row) not in references - protected]
    changes = {}
    for key, document in result.items():
        if document != documents[key]:
            counter = 'revision' if 'revision' in document else 'version'
            if counter in document:
                document[counter] += 1
            changes[key] = document
    return changes
