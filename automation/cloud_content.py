"""Cloud-owned catalogs, private configuration and encrypted result documents."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from pathlib import Path

from Crypto.Cipher import AES

from automation.cloud_protocol import json_bytes, MAX_REPORT_BYTES
from automation.runtime_paths import read_resource_bytes


class DocumentCipher:
    """AES-256-GCM using the same PyCryptodome dependency as the protocol runner."""
    def __init__(self, encoded_key):
        self.key = base64.b64decode(encoded_key, validate=True)
        if len(self.key) != 32:
            raise ValueError("云端数据密钥长度错误")

    def encrypt(self, value):
        nonce = os.urandom(12)
        cipher = AES.new(self.key, AES.MODE_GCM, nonce=nonce)
        ciphertext, tag = cipher.encrypt_and_digest(value)
        return base64.b64encode(nonce + tag + ciphertext)

    def decrypt(self, value):
        raw = base64.b64decode(value, validate=True)
        if len(raw) < 28:
            raise ValueError("云端加密数据损坏")
        cipher = AES.new(self.key, AES.MODE_GCM, nonce=raw[:12])
        return cipher.decrypt_and_verify(raw[28:], raw[12:28])


class CloudContent:
    def __init__(self, hub):
        self.hub = hub
        key_path = hub.root / "master.key"
        if not key_path.exists():
            if hub.db.execute("SELECT owner FROM cloud_documents LIMIT 1").fetchone():
                raise RuntimeError("数据加密密钥缺失，请恢复原 data/master.key；不能生成新密钥替代")
            key_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with os.fdopen(os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                    stream.write(base64.b64encode(os.urandom(32)))
            except FileExistsError:
                pass
        self.cipher = DocumentCipher(key_path.read_bytes())

    def management_query(self, user, action, query):
        from automation.management_queries import ManagementCache
        if not hasattr(self, '_management_cache'):
            self._management_cache = ManagementCache()
        # AES-GCM nonce/tag change on every write, including imports and other processes.
        stamps = self.hub.db.execute(
            "SELECT owner,name,substr(payload,1,96) AS stamp FROM cloud_documents WHERE owner IN (0,?) "
            "AND name IN ('profiles','protocol-catalog','generated-case-drafts','cases-mqtt','cases-ble','builtin-case-overrides') ORDER BY owner,name",
            (user,)).fetchall()
        version = tuple((r['owner'], r['name'], r['stamp']) for r in stamps)
        def load():
            result = {'profiles': self.profiles(), 'protocol-catalog': self.get(0, 'protocol-catalog'),
                      'generated-case-drafts': self.get(user, 'generated-case-drafts'),
                      'builtin-case-overrides': self.get(user, 'builtin-case-overrides', {})}
            for transport in ('mqtt', 'ble'):
                result['cases-' + transport] = self.catalog(user, transport)['catalog']
            return result
        return self._management_cache.query(user, version, load, action, query)

    def get(self, owner, name, default=None):
        row = self.hub.db.execute("SELECT payload FROM cloud_documents WHERE owner=? AND name=?", (owner, name)).fetchone()
        if not row:
            return default
        envelope = json.loads(self.cipher.decrypt(row["payload"].encode()))
        if "blob" in envelope:
            blob = envelope["blob"]
            if not re.fullmatch(r"[a-f0-9]{64}\.bin", blob):
                raise ValueError("云端文档索引损坏")
            path = self.hub.root / "documents" / str(owner) / blob
            return json.loads(self.cipher.decrypt(path.read_bytes()))
        return envelope["value"]

    def put(self, owner, name, value, *, commit=True):
        raw = json_bytes(value)
        # Large snapshots stay in cloud files, below MySQL 5.7's default packet limit.
        if len(raw) > 512 * 1024:
            encrypted = self.cipher.encrypt(raw)
            blob = hashlib.sha256(encrypted).hexdigest() + ".bin"
            folder = self.hub.root / "documents" / str(owner)
            folder.mkdir(parents=True, exist_ok=True)
            temporary = folder / (blob + ".partial")
            temporary.write_bytes(encrypted)
            temporary.replace(folder / blob)
            envelope = {"blob": blob}
        else:
            envelope = {"value": value}
        payload = self.cipher.encrypt(json_bytes(envelope)).decode()
        self.hub.db.execute("INSERT OR REPLACE INTO cloud_documents(owner,name,payload) VALUES(?,?,?)", (owner, name, payload))
        if commit:
            self.hub.db.commit()

    def preferences(self, owner):
        document = self.get(owner, "preferences", {})
        return {"preferences": {key: item["value"] for key, item in document.items() if item["value"] is not None},
                "preferenceVersions": {key: item["version"] for key, item in document.items()}}

    def save_preference(self, owner, body):
        from automation.cloud_hub import HubError
        key, value, version = body.get("key"), body.get("value"), body.get("version")
        if not isinstance(key, str) or not 1 <= len(key) <= 180 or not (value is None or isinstance(value, str)):
            raise HubError("配置键或内容格式错误")
        if type(version) is not int or version < 0 or (value is not None and len(value.encode()) > 1024 * 1024):
            raise HubError("配置版本或大小无效")
        document = self.get(owner, "preferences", {})
        if document.get(key, {}).get("version", 0) != version:
            raise HubError("配置已在其他页面修改，请刷新后重新编辑", 409)
        document[key] = {"version": version + 1, "value": value}
        if len(document) > 200 or len(json_bytes(document)) > 5 * 1024 * 1024:
            raise HubError("个人配置总量超过限制", 413)
        self.put(owner, "preferences", document)
        return {"ok": True, "version": version + 1}

    def catalog(self, user, protocol):
        from automation.cloud_hub import HubError
        if protocol not in {"mqtt", "ble"}:
            raise HubError("仅支持 MQTT/BLE 用例")
        empty = {"cases": [], "hiddenCaseIds": []}
        personal = self.get(user, "cases-" + protocol, empty)
        public = self.get(0, "cases-" + protocol, empty)
        public_ids = {item["id"] for item in public["cases"]}
        merged = {"cases": public["cases"] + [item for item in personal["cases"] if item["id"] not in public_ids],
                  "hiddenCaseIds": list(set(public["hiddenCaseIds"] + personal["hiddenCaseIds"]))}
        return {"ok": True, "protocol": protocol, "catalog": merged, "personalCatalog": personal, "publicCatalog": public,
                "personalVersion": personal.get("version", 0), "publicVersion": public.get("version", 0)}

    def save_catalog(self, user, body, public=False):
        from automation.cloud_hub import HubError
        from automation.custom_case_catalog import _normalize_section
        protocol = body.get("protocol")
        existing = self.catalog(user, protocol)
        version = existing["publicVersion" if public else "personalVersion"]
        if body.get("version", 0) != version:
            raise HubError("用例库已被其他页面更新，请重新加载后编辑", 409)
        normalized = _normalize_section(protocol, body.get("catalog"))
        normalized["version"] = version + 1
        if not public:
            public_ids = {item["id"] for item in existing["publicCatalog"]["cases"]}
            normalized["cases"] = [item for item in normalized["cases"] if item["id"] not in public_ids]
        self.put(0 if public else user, "cases-" + protocol, normalized)
        return self.catalog(user, protocol)

    def profiles(self):
        document = self.get(0, "profiles")
        if document is None:
            document = json.loads(read_resource_bytes("profiles", "device_profiles.json"))
            self.put(0, "profiles", document)
        return document

    def protocol_api(self, action, body):
        from automation.protocol_catalog_service import empty_document, operate

        document = self.get(0, "protocol-catalog", empty_document())
        model_ids = None
        model_protocol_types = None
        profiles = None
        if action in {"list", "bind", "unbind", "import", "edit", "publish", "save-feature-draft", "feature-definition", "operations", "validate-feature", "confirm-feature", "publish-feature", "rollback-feature", "recycle", "restore", "purge", "reset-model", "delete-protocol", "clear-protocols"}:
            from automation.device_profiles import DeviceProfileCatalog
            profile_list = DeviceProfileCatalog.from_document(self.profiles(), strict=True).list_published()
            profiles = {profile.model_id: profile for profile in profile_list}
            model_ids = set(profiles)
            model_protocol_types = {profile.model_id: profile.protocol_types for profile in profile_list}
        updated, response = operate(document, action, body, model_ids=model_ids,
                                    model_protocol_types=model_protocol_types, profiles=profiles)
        if updated["revision"] != document["revision"]:
            from automation.model_purge import purged_model, cleanup_cloud
            model_id = purged_model(document, body) if action == 'purge' else None
            if action in {'reset-model', 'delete-protocol', 'clear-protocols'}:
                model_id = body.get('modelId', '')
            if model_id is not None and (model_id or action == 'delete-protocol'):
                transform = None
                if action in {'delete-protocol', 'clear-protocols'}:
                    from automation.protocol_removal import cleanup_protocol_documents
                    transform = lambda documents: cleanup_protocol_documents(documents, model_id, body,
                        clear=action == 'clear-protocols')
                updated = cleanup_cloud(self, document, updated, model_id, transform=transform, reuse=action == 'reset-model')
                response.update(updated)
            else:
                self.put(0, "protocol-catalog", updated)
        from automation.management_queries import compact_protocol_response
        return compact_protocol_response(response, body)

    def generated_case_draft_api(self, user, action, body):
        from automation.generated_case_draft_service import empty_document, operate
        from automation.protocol_catalog_service import empty_document as empty_protocol_document

        document = self.get(user, "generated-case-drafts", empty_document())
        model_id = str((body or {}).get("modelId") or "").strip()
        if action in {"generate", "simulate", "review", "review-batch"} or (action == "save" and isinstance((body or {}).get("draft"), dict)):
            from automation.device_profiles import DeviceProfileCatalog
            profiles = DeviceProfileCatalog.from_document(self.profiles(), strict=True)
            resolution = profiles.resolve_model(model_id or ((body or {}).get("draft") or {}).get("modelId", ""))
            if resolution.blocked or resolution.profile is None:
                raise ValueError("型号必须是已发布型号")
        from automation.device_profiles import DeviceProfileCatalog
        published_profiles = {profile.model_id: profile for profile in DeviceProfileCatalog.from_document(self.profiles(), strict=True).list_published()}
        protocol_document = self.get(0, "protocol-catalog", empty_protocol_document())
        updated, response = operate(
            document, action, body, protocol_document=protocol_document,
            reviewer=f"user:{int(user)}" if action in {"review", "review-batch"} else None,
            profiles=published_profiles,
        )
        if updated["revision"] != document["revision"]:
            self.put(user, "generated-case-drafts", updated)
        return response

    def builtin_case_override_api(self, user, body):
        from automation.builtin_case_overrides import list_drafts, save_draft
        document = self.get(user, "builtin-case-overrides", {"version": 1, "drafts": []})
        if body is None:
            return list_drafts(store=document)
        from automation.device_profiles import DeviceProfileCatalog
        model_ids = {profile.model_id for profile in DeviceProfileCatalog.from_document(self.profiles(), strict=True).list_published()}
        response = save_draft(body, store=document, allowed_model_ids=model_ids)
        self.put(user, "builtin-case-overrides", document)
        return response

    def profile_api(self, path, body, actor):
        from automation.device_profiles import DeviceProfileCatalog
        from automation.device_profile_service import (
            device_profile_catalog_payload, preview_device_profile, save_device_profile_draft, publish_device_profile,
        )
        content = self

        class StoredCatalog(DeviceProfileCatalog):
            def save(self, path=None):
                content.put(0, "profiles", self.to_dict())

        catalog = StoredCatalog.from_document(self.profiles())
        from automation.protocol_catalog_service import empty_document
        protocol_document = self.get(0, "protocol-catalog", empty_document())
        body = {**body, "actor": actor}
        if path == "/api/device-profiles":
            return device_profile_catalog_payload(catalog, protocol_document)
        if path.endswith("/preview"):
            return preview_device_profile(body, catalog=catalog, protocol_catalog_document=protocol_document)
        if path.endswith("/drafts"):
            return save_device_profile_draft(body, catalog=catalog, protocol_catalog_document=protocol_document)
        return publish_device_profile(path.split("/")[-2], body, catalog=catalog, protocol_catalog_document=protocol_document)

    def resources(self, user):
        resources = self.get(user, "resources", {})
        values = []
        for item in resources.values():
            path = self.hub.root / "resources" / str(user) / item["blob"]
            data = self.cipher.decrypt(path.read_bytes())
            values.append({**{k: v for k, v in item.items() if k != "blob"}, "data": base64.b64encode(data).decode()})
        return {"ok": True, "resources": values}

    def save_resource(self, user, body, delete=False):
        from automation.cloud_hub import HubError
        file_type = body.get("fileType")
        if type(file_type) is not int or not 0 <= file_type <= 8:
            raise HubError("资源类型无效")
        resources = self.get(user, "resources", {})
        old = resources.get(str(file_type))
        if delete:
            resources.pop(str(file_type), None)
        else:
            name = body.get("name")
            if not isinstance(name, str) or not 1 <= len(name) <= 200 or "/" in name or "\\" in name:
                raise HubError("资源名称无效")
            data = base64.b64decode(body.get("data", ""), validate=True)
            if not 0 < len(data) <= MAX_REPORT_BYTES:
                raise HubError("资源文件必须在 100 MiB 以内", 413)
            if len(data) + sum(item["size"] for key, item in resources.items() if key != str(file_type)) > MAX_REPORT_BYTES:
                raise HubError("个人资源总大小不能超过 100 MiB", 413)
            md5 = hashlib.md5(data).hexdigest()
            if body.get("md5", "").lower() != md5:
                raise HubError("资源 MD5 不匹配")
            blob = hashlib.sha256(data).hexdigest() + ".bin"
            folder = self.hub.root / "resources" / str(user)
            folder.mkdir(parents=True, exist_ok=True)
            temporary = folder / (blob + ".partial")
            temporary.write_bytes(self.cipher.encrypt(data))
            temporary.replace(folder / blob)
            resources[str(file_type)] = {"fileType": file_type, "name": name, "md5": md5,
                "size": len(data), "expectedVersion": str(body.get("expectedVersion", ""))[:100], "blob": blob}
        self.put(user, "resources", resources)
        if old and old["blob"] not in {item["blob"] for item in resources.values()}:
            (self.hub.root / "resources" / str(user) / old["blob"]).unlink(missing_ok=True)
        return {"ok": True}
