"""Offline, scoped catalog import; accounts, credentials and other owners are untouched."""
from copy import deepcopy
from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
from types import SimpleNamespace


def merge_rows(existing, incoming, key, *, immutable=False):
    result = {key(row): deepcopy(row) for row in existing}
    for row in incoming:
        identity = key(row)
        if immutable and identity in result and result[identity] != row:
            raise ValueError(f'已发布协议版本冲突，未导入：{identity}')
        result[identity] = deepcopy(row)
    return list(result.values())


def merge_documents(existing, incoming, name):
    from automation.protocol_catalog_service import normalize_document as normalize_protocol
    from automation.generated_case_draft_service import normalize_document as normalize_cases
    from automation.device_profiles import DeviceProfileCatalog
    result = deepcopy(existing or incoming)
    if name == 'profiles':
        result['profiles'] = merge_rows(result.get('profiles', []), incoming['profiles'], lambda r: r['profileId'])
        DeviceProfileCatalog.from_document(result, strict=True)
    elif name == 'protocol-catalog':
        keys = {
            'drafts': lambda r: r['draftId'],
            'published': lambda r: (r['adapterId'], r['transport'], r['version']),
            'bindings': lambda r: (r['modelId'], r['reference']['transport']),
            'protocolTypes': lambda r: r['id'],
            'recycleBin': lambda r: r['id'],
            'featureReleases': lambda r: r['revisionId'],
            'featureSelections': lambda r: (json.dumps(r['base'], sort_keys=True), r['featureId']),
        }
        for field, key in keys.items():
            result['catalog'][field] = merge_rows(result['catalog'].get(field, []), incoming['catalog'].get(field, []), key,
                                                  immutable=field in ('published', 'featureReleases'))
        result = normalize_protocol(result)
    elif name == 'generated-case-drafts':
        result['drafts'] = merge_rows(result.get('drafts', []), incoming['drafts'], lambda r: (r.get('modelId', ''), r['caseId']))
        for field in ('dangerousCases', 'configurationSupplements'):
            result[field] = {**result.get(field, {}), **deepcopy(incoming.get(field, {}))}
        result = normalize_cases(result)
    elif name == 'builtin-case-overrides':
        result['drafts'] = merge_rows(result.get('drafts', []), incoming['drafts'],
                                      lambda r: (r.get('modelId', ''), r['transport'], r['caseId']))
    elif name in ('cases-mqtt', 'cases-ble'):
        from automation.custom_case_catalog import _normalize_section
        result['cases'] = merge_rows(result.get('cases', []), incoming['cases'], lambda r: r['id'])
        result['hiddenCaseIds'] = sorted(set(result.get('hiddenCaseIds', [])) | set(incoming.get('hiddenCaseIds', [])))
        normalized = _normalize_section(name.removeprefix('cases-'), result)
        result.update(normalized)
        result.setdefault('version', 0)
    else:
        raise ValueError('不允许导入此类数据')
    if existing is not None and name in ('protocol-catalog', 'generated-case-drafts'):
        result['revision'] = existing['revision']
        if result != existing:
            result['revision'] += 1
    if existing is not None and name in ('cases-mqtt', 'cases-ble'):
        result['version'] = existing.get('version', 0)
        if result != existing:
            result['version'] += 1
    return result


NAMES = {'profiles', 'protocol-catalog', 'generated-case-drafts', 'builtin-case-overrides', 'cases-mqtt', 'cases-ble'}


def plan_import(content, bundle, account_id):
    if bundle.get('schemaVersion') != 1 or set(bundle.get('documents', {})) != NAMES:
        raise ValueError('数据包格式不完整或包含不允许的数据类型')
    plan = []
    for name, incoming in bundle['documents'].items():
        owner = 0 if name in ('profiles', 'protocol-catalog') else account_id
        old = content.get(owner, name)
        merged = merge_documents(old, incoming, name)
        if merged != old:
            plan.append((owner, name, merged))
    return plan


def apply_import(content, plan, *, now=None):
    """Keep encrypted originals and commit all changed documents together."""
    db = content.hub.db
    stamp = now or datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder = content.hub.root / 'import-backups' / stamp
    folder.mkdir(parents=True, mode=0o700)
    rows = []
    for owner, name, _ in plan:
        row = db.execute('SELECT payload FROM cloud_documents WHERE owner=? AND name=?', (owner, name)).fetchone()
        rows.append({'owner': owner, 'name': name, 'payload': row['payload'] if row else None})
    backup = folder / 'documents.json'
    with os.fdopen(os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w', encoding='utf-8') as stream:
        json.dump({'schemaVersion': 1, 'rows': rows}, stream, ensure_ascii=False)
    # Existing blob files are immutable and retained; rollback reuses their original references.
    db.begin()
    try:
        for owner, name, document in plan:
            content.put(owner, name, document, commit=False)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return backup


def main():
    parser = argparse.ArgumentParser(description='停服务后导入本机型号和用例；默认仅预览，不写数据库')
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--account', default='admin')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    from automation.cloud_settings import load_settings
    from automation.cloud_database import connect_database
    from automation.cloud_content import CloudContent
    settings = load_settings(args.config)
    if args.apply:
        with socket.socket() as probe:
            try:
                probe.bind(('0.0.0.0', settings.port))
            except OSError:
                parser.error('服务端口仍被占用，请先执行 bash start_server.sh stop')
    if not (settings.storage / 'master.key').is_file():
        parser.error('原服务器 data/master.key 不存在，禁止初始化新密钥代替')
    raw = args.data.read_bytes()
    bundle = json.loads(raw)
    db = connect_database(settings.storage, {'engine': settings.database, 'mysql': settings.mysql})
    try:
        account = db.execute('SELECT id,role FROM users WHERE name=?', (args.account,)).fetchone()
        if account is None or account['role'] != 'admin':
            raise ValueError('目标管理员账号不存在，未导入；本工具不创建或修改账号')
        content = CloudContent(SimpleNamespace(root=settings.storage, db=db))
        plan = plan_import(content, bundle, account['id'])
        print(json.dumps({'account': args.account, 'sha256': hashlib.sha256(raw).hexdigest(),
                          'changedDocuments': [name for _, name, _ in plan], 'summary': bundle.get('summary', {})}, ensure_ascii=False, indent=2))
        if args.apply and plan:
            backup = apply_import(content, plan)
            print('导入完成；加密原数据备份：', backup)
        elif args.apply:
            print('数据已一致，无需重复写入')
        else:
            print('预览完成，尚未写入；确认后加 --apply 执行')
    finally:
        db.close()


if __name__ == '__main__':
    main()
