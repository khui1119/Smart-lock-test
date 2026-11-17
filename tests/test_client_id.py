"""HTTP-origin compatibility without sending commands to a device."""
from pathlib import Path
import subprocess


def test_client_ids_with_and_without_secure_context_crypto():
    root = Path(__file__).resolve().parents[1]
    script = r'''
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { createClientId } from './web/client-id.mjs';
const original = Object.getOwnPropertyDescriptor(globalThis, 'crypto');
const use = value => Object.defineProperty(globalThis, 'crypto', { configurable: true, value });
try {
  use({ randomUUID() { return 'native-id'; } });
  assert.equal(createClientId(), 'native-id');
  // HTTP browsers expose getRandomValues, but not randomUUID.
  for (const crypto of [{ getRandomValues: webcrypto.getRandomValues.bind(webcrypto) }, undefined]) {
    use(crypto);
    const ids = Array.from({ length: 100 }, createClientId);
    assert.equal(new Set(ids).size, 100);
    for (const id of ids) {
      assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
      assert.match(id.replaceAll('-', ''), /^[0-9a-f]{32}$/, 'MQTT CRUD run ID retains its format');
    }
  }
} finally {
  if (original) Object.defineProperty(globalThis, 'crypto', original);
  else delete globalThis.crypto;
}
'''
    result = subprocess.run(['node', '--input-type=module', '--eval', script], cwd=root,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr
