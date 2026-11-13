"""Shared, server-derived CRUD links for reviewed imported protocols."""
from copy import deepcopy
import hashlib
import re
from automation.imported_case_closure import operation, closure_plan
from automation.catalog_recycle import is_deleted


ACTIONS = {'insert': 0, 'add': 0, 'create': 0, 'get': 1, 'query': 1, 'read': 1,
           'modify': 2, 'update': 2, 'del': 3, 'delete': 3, 'clear': 4}


def crud_links(document, drafts):
    """Keep links within a model/revision; never infer an operation from a title alone."""
    protocols = {p['revisionId']: p for p in document.get('catalog', {}).get('published', [])}
    groups = {}
    for draft in drafts.get('drafts', []):
        if (draft.get('transport') != 'mqtt' or draft.get('caseType') != 'single'
                or draft.get('direction') == 'event' or draft.get('expectedStatus') not in ('success', 'OK')
                or draft.get('requiresSpecification') or draft.get('reviewRequirements')
                or not isinstance(draft.get('request'), dict)):
            continue
        model, revision = draft.get('modelId'), draft.get('protocolRevisionId')
        feature = next((f for f in protocols.get(revision, {}).get('metadata', {}).get('features', [])
                        if f['id'] == draft.get('featureId')), {})
        action, resource = operation(feature)
        if not resource or resource.lower() == 'config' or action not in ACTIONS:
            continue
        if any(is_deleted(document, model, kind, 'mqtt', value) for kind, value in
               [('case', draft['caseId']), ('feature', draft.get('featureId'))]):
            continue
        groups.setdefault((model, revision, resource), []).append((ACTIONS[action], draft))
    links = {}
    for (model, revision, resource), entries in groups.items():
        identity = resource[0].lower() + resource[1:] + 'Id'
        creators = [d for rank, d in entries if rank == 0]
        # One reviewed baseline per resource; other create variants remain independent tests.
        creators.sort(key=lambda d: (d.get('review', {}).get('status') != 'confirmed', bool(d.get('generation')), d['caseId']))
        creator = next((d for d in creators if records(d['request'].get('data'), identity)), None)
        if not creator:
            continue
        probe = deepcopy(creator)
        probe_link = {'identity': identity, 'stage': 0}
        probe['request']['data'], _ = linked_data(probe, probe_link, creator, '0' * 32)
        if closure_plan(probe, document, drafts)['kind'] != 'entity':
            continue
        included = [(rank, d) for rank, d in entries if rank != 0 or d is creator]
        previous = []
        for rank in range(5):
            stage = sorted((d for r, d in included if r == rank), key=lambda d: d['caseId'])
            for draft in stage:
                links[(model, draft['caseId'])] = {'resource': resource, 'identity': identity, 'stage': rank,
                    'creator': creator['caseId'], 'dependencies': list(previous)}
            if stage:
                previous = [d['caseId'] for d in stage]
    # Foreign IDs are linked only when their sample values match a declared creator.
    by_id = {(d.get('modelId'), d['caseId']): d for d in drafts.get('drafts', [])}
    for key, link in links.items():
        if link['stage'] != 0:
            continue
        data = by_id[key]['request'].get('data')
        for parent_key, parent in links.items():
            if parent['stage'] != 0 or parent_key == key or parent_key[0] != key[0]:
                continue
            if by_id[parent_key].get('protocolRevisionId') != by_id[key].get('protocolRevisionId'):
                continue
            parent_rows = records(by_id[parent_key]['request'].get('data'), parent['identity'])
            old_ids = {row[parent['identity']] for row in parent_rows}
            if any(isinstance(row.get(parent['identity']), str) and row.get(parent['identity']) in old_ids for row in records(data, link['identity'])):
                link['dependencies'].append(parent['creator'])
                for child_key, child in links.items():
                    if child_key[0] == key[0] and child['creator'] == link['creator']:
                        child.setdefault('parents', []).append(parent['creator'])
                for parent_step_key, parent_step in links.items():
                    if parent_step_key[0] == key[0] and parent_step['creator'] == parent['creator'] and parent_step['stage'] >= 3:
                        parent_step.setdefault('orderAfter', []).extend(k[1] for k, v in links.items()
                            if k[0] == key[0] and v['creator'] == link['creator'] and v['stage'] >= 3)
    return links


def records(data, identity):
    rows = data if isinstance(data, list) else [data]
    if not rows or any(not isinstance(row, dict) or not isinstance(row.get(identity), str)
                       or not row[identity] for row in rows):
        return []
    return rows


def linked_data(draft, link, creator, run_id):
    """Allocate stable test IDs for a batch, including duplicate IDs in document samples."""
    if not re.fullmatch(r'[a-f0-9]{32}', str(run_id)):
        raise ValueError('联动测试批次标识无效')
    identity = link['identity']
    source = records(creator['request'].get('data'), identity)
    if not source:
        raise ValueError('新增用例缺少明确对象 ID，无法联动')
    rows = [deepcopy(row) for row in source]
    for index, row in enumerate(rows):
        original = row[identity]
        digest = hashlib.sha256(f"{run_id}:{creator['caseId']}:{index}".encode()).hexdigest()
        row[identity] = (str(int(digest, 16)).zfill(len(original))[-len(original):]
                         if original.isdigit() else digest[:min(len(original), 32)])
    stage = link['stage']
    data = deepcopy(draft['request'].get('data'))
    if stage == 0:
        return rows if isinstance(data, list) else rows[0], rows
    if stage == 1:
        return data, rows
    if stage == 2:
        updates = data if isinstance(data, list) else [data]
        if not updates or any(not isinstance(row, dict) for row in updates):
            raise ValueError('修改用例的数据结构无法与新增对象关联')
        targets = []
        for index, update in enumerate(updates):
            matches = [row for row in rows if 'type' in update and str(row.get('type')) == str(update['type'])]
            target = matches[0] if len(matches) == 1 else rows[index] if len(updates) == len(rows) else rows[0] if len(rows) == 1 else None
            if target is None:
                raise ValueError('修改用例与新增对象数量或类型不匹配')
            update[identity] = target[identity]
            targets.append(target)
        return updates if isinstance(data, list) else updates[0], targets
    if stage == 3:
        ids = [row[identity] for row in rows]
        if isinstance(data, list):
            return ids, rows
        if isinstance(data, dict) and identity + 's' in data:
            # Do not retain an example's unrelated userIds or alternate deletion selector.
            return {identity + 's': ids}, rows
        if isinstance(data, dict) and identity in data and len(ids) == 1:
            return {**data, identity: ids[0]}, rows
        raise ValueError('删除用例缺少对应对象 ID 的删除方式')
    return data, rows
