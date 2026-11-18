"""Remove a purged model's live records while retaining protocols used elsewhere."""
from copy import deepcopy
import json


DOCUMENT_NAMES = ('profiles', 'protocol-catalog', 'generated-case-drafts',
                  'builtin-case-overrides', 'cases-mqtt', 'cases-ble')


def purged_model(document, body):
    entry = next((row for row in document.get('catalog', {}).get('recycleBin', [])
                  if row.get('id') == body.get('id') and row.get('kind') == 'model'), None)
    return entry.get('modelId') if entry else None


def cleanup_documents(documents, model_id):
    """Return changed documents, keyed by (owner, name), without mutating input."""
    result = deepcopy(documents)
    original = documents[(0, 'protocol-catalog')]['catalog']
    catalog = result[(0, 'protocol-catalog')]['catalog']
    candidates = set()
    protected = set()
    def reference(value):
        return (value.get('adapterId'), value.get('transport'), value.get('version'))
    protocol_drafts = [*original.get('drafts', []),
                       *(row['draft'] for row in original.get('recycleBin', []) if row.get('kind') == 'draft')]
    owned_sources = {row.get('sourceReference') for row in protocol_drafts
                     if row.get('targetModelId') == model_id}
    for binding in original.get('bindings', []):
        (candidates if binding.get('modelId') == model_id else protected).add(reference(binding['reference']))
    for row in original.get('published', []):
        if row.get('sourceReference') in owned_sources:
            candidates.add(reference(row))
    for draft in protocol_drafts:
        if draft.get('targetModelId') != model_id:
            protected.add(reference(draft.get('fields', {}).get('featureEditBase') or draft.get('fields', {})))
            for published in original.get('published', []):
                if published.get('sourceReference') == draft.get('sourceReference'):
                    protected.add(reference(published))
    published_by_revision = {row['revisionId']: row for row in original.get('published', [])}
    def protect_references(value):
        if isinstance(value, dict):
            if all(isinstance(value.get(key), str) for key in ('adapterId', 'transport', 'version')):
                protected.add(reference(value))
            revision = value.get('protocolRevisionId')
            published = published_by_revision.get(revision) if isinstance(revision, str) else None
            if published:
                protected.add(reference(published))
            for child in value.values():
                protect_references(child)
        elif isinstance(value, list):
            for child in value:
                protect_references(child)
    for name in ('featureReleases', 'featureSelections'):
        protect_references([row for row in original.get(name, []) if row.get('base', {}).get('modelId') != model_id])
    for (owner, name), document in result.items():
        if name in ('generated-case-drafts', 'builtin-case-overrides'):
            for draft in document.get('drafts', []):
                published = published_by_revision.get(draft.get('protocolRevisionId'))
                if published:
                    (candidates if draft.get('modelId') == model_id else protected).add(reference(published))
            document['drafts'] = [row for row in document.get('drafts', []) if row.get('modelId') != model_id]
            protect_references(document['drafts'])
            if name == 'generated-case-drafts':
                for key in ('dangerousCases', 'configurationSupplements'):
                    if key in document:
                        def belongs(identity):
                            try:
                                parts = json.loads(identity)
                            except (ValueError, TypeError):
                                return False
                            return isinstance(parts, list) and parts and parts[0] == model_id
                        document[key] = {k: v for k, v in document[key].items() if not belongs(k)}
        elif name in ('cases-mqtt', 'cases-ble'):
            removed = {row['id'] for row in document.get('cases', []) if row.get('modelId') == model_id}
            document['cases'] = [row for row in document.get('cases', []) if row.get('modelId') != model_id]
            protect_references(document['cases'])
            remaining = {row['id'] for row in document['cases']}
            document['hiddenCaseIds'] = [key for key in document.get('hiddenCaseIds', []) if key not in removed or key in remaining]
        elif name == 'profiles':
            document['profiles'] = [row for row in document.get('profiles', [])
                                    if not any((row.get(state) or {}).get('modelId') == model_id for state in ('draft', 'published'))]
            protect_references(document['profiles'])
    catalog['bindings'] = [row for row in catalog.get('bindings', []) if row.get('modelId') != model_id]
    catalog['drafts'] = [row for row in catalog.get('drafts', []) if row.get('targetModelId') != model_id]
    catalog['published'] = [row for row in catalog.get('published', []) if reference(row) not in candidates - protected]
    for key in ('featureReleases', 'featureSelections'):
        if key in catalog:
            catalog[key] = [row for row in catalog[key] if row.get('base', {}).get('modelId') != model_id]
    catalog['recycleBin'] = [row for row in catalog.get('recycleBin', [])
                             if row.get('modelId') != model_id or row.get('kind') == 'model']
    for key, document in result.items():
        if document != documents[key]:
            counter = 'revision' if 'revision' in document else 'version'
            if counter in document:
                document[counter] += 1
    from automation.protocol_catalog import ProtocolCatalog
    ProtocolCatalog.from_dict(catalog)
    return {key: document for key, document in result.items() if document != documents[key]}


def cleanup_cloud(content, original, updated, model_id, *, transform=None, reuse=False):
    documents = {(0, 'protocol-catalog'): original}
    for row in content.hub.db.execute('SELECT owner,name FROM cloud_documents').fetchall():
        if row['name'] in DOCUMENT_NAMES and row['name'] != 'protocol-catalog':
            documents[(row['owner'], row['name'])] = content.get(row['owner'], row['name'])
    changes = transform(documents) if transform else cleanup_documents(documents, model_id)
    # Keep the validated purge's permanent model tombstone and its revision.
    catalog = changes.get((0, 'protocol-catalog'), deepcopy(original))
    catalog['revision'] = updated['revision']
    if not transform:
        catalog['catalog']['recycleBin'] = [row for row in updated['catalog'].get('recycleBin', [])
                                          if row.get('modelId') != model_id or not reuse and row.get('kind') == 'model']
    changes[(0, 'protocol-catalog')] = catalog
    db = content.hub.db
    db.begin()
    try:
        for (owner, name), document in changes.items():
            content.put(owner, name, document, commit=False)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return catalog


def cleanup_local(path, original, updated, model_id, *, transform=None, reuse=False):
    """Write each private file atomically; keep the recycled model until all writes succeed.

    If a write fails, the original recycle entry remains available for an idempotent retry.
    """
    root = path.parent.parent if path.parent.name == 'profiles' else path.parent
    paths = {'profiles': root / 'profiles/device_profiles.json',
             'generated-case-drafts': root / 'config/generated_case_drafts.json',
             'builtin-case-overrides': root / 'config/builtin_case_overrides.json'}
    custom_path = root / 'config/custom_cases.json'
    documents = {(0, 'protocol-catalog'): original}
    for name, target in paths.items():
        if target.exists():
            documents[(0, name)] = json.loads(target.read_text(encoding='utf-8'))
    custom = json.loads(custom_path.read_text(encoding='utf-8')) if custom_path.exists() else {}
    for transport in ('mqtt', 'ble'):
        if transport in custom:
            documents[(0, 'cases-' + transport)] = custom[transport]
    changes = transform(documents) if transform else cleanup_documents(documents, model_id)
    catalog = changes.pop((0, 'protocol-catalog'), deepcopy(original))
    catalog['revision'] = updated['revision']
    if not transform:
        catalog['catalog']['recycleBin'] = [row for row in updated['catalog'].get('recycleBin', [])
                                          if row.get('modelId') != model_id or not reuse and row.get('kind') == 'model']
    def write(target, document):
        temporary = target.with_suffix('.tmp')
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    for (_, name), document in changes.items():
        if name.startswith('cases-'):
            custom[name.removeprefix('cases-')] = document
        else:
            write(paths[name], document)
    if any(name.startswith('cases-') for _, name in changes):
        write(custom_path, custom)
    return catalog
