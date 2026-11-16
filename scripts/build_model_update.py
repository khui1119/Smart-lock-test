"""Build one private update kit containing programs, bridge and local catalog data."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import build_cloud_packages
from automation.cloud_model_transfer import merge_documents


def export_bundle(root):
    paths = {
        'profiles': root / 'profiles/device_profiles.json',
        'protocol-catalog': root / 'profiles/protocol_catalog.json',
        'generated-case-drafts': root / 'config/generated_case_drafts.json',
        'builtin-case-overrides': root / 'config/builtin_case_overrides.json',
        'custom': root / 'config/custom_cases.json',
    }
    raw = {name: path.read_bytes() for name, path in paths.items()}
    documents = {name: json.loads(value) for name, value in raw.items()}
    custom = documents.pop('custom')
    for protocol in ('mqtt', 'ble'):
        documents['cases-' + protocol] = custom[protocol]
    documents = {name: merge_documents(None, document, name) for name, document in documents.items()}
    if any(path.read_bytes() != raw[name] for name, path in paths.items()):
        raise RuntimeError('导出期间本机数据发生变化，请重新打包')
    return {'schemaVersion': 1, 'createdAt': datetime.now(timezone.utc).isoformat(),
            'summary': {'models': [row['profileId'] for row in documents['profiles']['profiles']],
                        'publishedProtocols': len(documents['protocol-catalog']['catalog']['published']),
                        'protocolDrafts': len(documents['protocol-catalog']['catalog']['drafts']),
                        'generatedCases': len(documents['generated-case-drafts']['drafts']),
                        'dangerousFlags': len(documents['generated-case-drafts'].get('dangerousCases', {}))},
            'documents': documents}


def build():
    bundle = export_bundle(ROOT)
    out = build_cloud_packages.build()
    kit = out / 'server-update-with-data'
    (kit / 'downloads').mkdir(parents=True)
    for name in ('devicetest-server.pyz', 'devicetest-web.zip'):
        shutil.copy2(out / name, kit / name)
    for name in ('start_server.sh', 'requirements-cloud.txt', 'downloads/DeviceTestBridge.exe'):
        shutil.copy2(ROOT / name, kit / name)
    for source, name in [('scripts/import_model_data.py', 'import_model_data.py'),
                         ('scripts/update_server_with_data.sh', 'update_server.sh'),
                         ('docs/CLOUD_DATA_UPDATE.md', '更新说明.md')]:
        # Shell scripts are LF even when Git checked out CRLF on Windows.
        (kit / name).write_text((ROOT / source).read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
    (kit / 'model-data.json').write_text(json.dumps(bundle, ensure_ascii=False), encoding='utf-8')
    files = sorted(path for path in kit.rglob('*') if path.is_file())
    checksums = ''.join(hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + path.relative_to(kit).as_posix() + '\n' for path in files)
    (kit / 'SHA256SUMS').write_text(checksums, encoding='utf-8', newline='\n')
    target = out / 'devicetest-update-with-data.zip'
    with ZipFile(target, 'w', ZIP_DEFLATED) as archive:
        for path in sorted(kit.rglob('*')):
            if path.is_file():
                archive.write(path, path.relative_to(kit).as_posix())
    print(json.dumps(bundle['summary'], ensure_ascii=False))
    print(target)
    return target


if __name__ == '__main__':
    build()
