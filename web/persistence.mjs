import { scopedStorageKey } from "./storage-scope.mjs";
const PAGE_CONFIG_STORAGE_KEY = scopedStorageKey("protocolAutomationPageConfigV1");
const BLE_AUTH_KEY_HISTORY_STORAGE_KEY = scopedStorageKey("protocolAutomationBleAuthKeyHistoryV1");
const SHARED_BLE_CONNECTION_STORAGE_KEY = scopedStorageKey("protocolAutomationSharedBleConnectionV1");
const BLE_AUTH_KEY_HISTORY_LIMIT = 12;
const BLE_RESOURCE_DB_NAME = scopedStorageKey("protocolAutomationBleResources");
const BLE_RESOURCE_STORE_NAME = "resources";
const BLE_RESOURCE_DB_VERSION = 1;
let pageConfigScope = "default";


export function setPageConfigScope(scope) {
  const normalized = String(scope || "default").trim().replace(/[^A-Za-z0-9_-]/g, "_");
  pageConfigScope = normalized || "default";
}


function pageConfigStorageKey() {
  return pageConfigScope === "default"
    ? PAGE_CONFIG_STORAGE_KEY
    : `${PAGE_CONFIG_STORAGE_KEY}:${pageConfigScope}`;
}


export function bindPersistentFields(fields) {
  fields.forEach((field) => {
    field.addEventListener("input", () => persistPageConfig(fields));
    field.addEventListener("change", () => persistPageConfig(fields));
  });
}


export function persistPageConfig(fields) {
  try {
    const values = Object.fromEntries(fields.map((field) => [field.id, field.value]));
    window.localStorage.setItem(pageConfigStorageKey(), JSON.stringify(values));
  } catch (error) {
    console.warn("保存页面配置失败", error);
  }
}


export function restorePersistentFields(fields) {
  try {
    const values = JSON.parse(window.localStorage.getItem(pageConfigStorageKey()) || "{}");
    if (!values || typeof values !== "object" || Array.isArray(values)) return;
    fields.forEach((field) => {
      if (Object.prototype.hasOwnProperty.call(values, field.id)) {
        field.value = String(values[field.id] ?? "");
      }
    });
  } catch (error) {
    console.warn("恢复页面配置失败", error);
  }
}


export function readBleAuthKeyHistory(storage = window.localStorage) {
  try {
    const values = JSON.parse(storage.getItem(BLE_AUTH_KEY_HISTORY_STORAGE_KEY) || "[]");
    if (!Array.isArray(values)) return [];
    return [...new Set(values.map((item) => String(item || "").trim()).filter(Boolean))]
      .slice(0, BLE_AUTH_KEY_HISTORY_LIMIT);
  } catch (error) {
    console.warn("读取 BLE 认证秘钥历史失败", error);
    return [];
  }
}


export function writeBleAuthKeyHistory(values, storage = window.localStorage) {
  const normalized = [...new Set((values || []).map((item) => String(item || "").trim()).filter(Boolean))]
    .slice(0, BLE_AUTH_KEY_HISTORY_LIMIT);
  try {
    storage.setItem(BLE_AUTH_KEY_HISTORY_STORAGE_KEY, JSON.stringify(normalized));
  } catch (error) {
    console.warn("保存 BLE 认证秘钥历史失败", error);
  }
  return normalized;
}


export function readSharedBleConnection(storage = window.localStorage) {
  try {
    const value = JSON.parse(storage.getItem(SHARED_BLE_CONNECTION_STORAGE_KEY) || "{}");
    if (!value || typeof value !== "object" || Array.isArray(value)) return {};
    return {
      keyword: String(value.keyword || ""),
      address: String(value.address || ""),
      authKey: String(value.authKey || ""),
      timeout: Number(value.timeout) || 8,
    };
  } catch (error) {
    console.warn("读取共享 BLE 门锁连接配置失败", error);
    return {};
  }
}


export function writeSharedBleConnection(value, storage = window.localStorage) {
  const normalized = {
    keyword: String(value?.keyword || "").trim(),
    address: String(value?.address || ""),
    authKey: String(value?.authKey || "").trim(),
    timeout: Number(value?.timeout) || 8,
  };
  try {
    storage.setItem(SHARED_BLE_CONNECTION_STORAGE_KEY, JSON.stringify(normalized));
  } catch (error) {
    console.warn("保存共享 BLE 门锁连接配置失败", error);
  }
  return normalized;
}


function openBleResourceDatabase() {
  return new Promise((resolve, reject) => {
    if (!window.indexedDB) {
      reject(new Error("当前浏览器不支持 IndexedDB"));
      return;
    }
    const request = window.indexedDB.open(BLE_RESOURCE_DB_NAME, BLE_RESOURCE_DB_VERSION);
    request.onupgradeneeded = () => {
      const database = request.result;
      if (!database.objectStoreNames.contains(BLE_RESOURCE_STORE_NAME)) {
        database.createObjectStore(BLE_RESOURCE_STORE_NAME, { keyPath: "fileType" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error("打开 BLE 资源数据库失败"));
  });
}


export async function saveBleResourceRecord(resource) {
  const database = await openBleResourceDatabase();
  try {
    await new Promise((resolve, reject) => {
      const transaction = database.transaction(BLE_RESOURCE_STORE_NAME, "readwrite");
      transaction.objectStore(BLE_RESOURCE_STORE_NAME).put({
        name: resource.name,
        fileType: Number(resource.fileType),
        size: Number(resource.size),
        md5: resource.md5,
        bytes: resource.bytes,
        expectedVersion: resource.expectedVersion || "",
      });
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(transaction.error || new Error("保存 BLE 资源文件失败"));
      transaction.onabort = () => reject(transaction.error || new Error("保存 BLE 资源文件已取消"));
    });
  } finally {
    database.close();
  }
}


export async function loadBleResourceRecords() {
  const database = await openBleResourceDatabase();
  try {
    return await new Promise((resolve, reject) => {
      const transaction = database.transaction(BLE_RESOURCE_STORE_NAME, "readonly");
      const request = transaction.objectStore(BLE_RESOURCE_STORE_NAME).getAll();
      request.onsuccess = () => resolve(request.result || []);
      request.onerror = () => reject(request.error || new Error("读取 BLE 资源文件失败"));
    });
  } finally {
    database.close();
  }
}
