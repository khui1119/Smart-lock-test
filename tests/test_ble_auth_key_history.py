from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_ble_auth_key_history_has_select_and_delete_controls():
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    history_js = (ROOT / "web" / "ble-auth-key-history.mjs").read_text(encoding="utf-8")
    persistence = (ROOT / "web" / "persistence.mjs").read_text(encoding="utf-8")

    assert 'id="bleAuthKeyHistory"' in index_html
    assert 'id="bleAuthKeyHistoryToggle"' in index_html
    assert "readBleAuthKeyHistory" in persistence
    assert "writeBleAuthKeyHistory" in persistence
    assert "bindBleAuthKeyHistory" in history_js
    assert 'remove.textContent = "×"' in history_js
    assert 'fields.input.addEventListener("change", controller.remember)' in history_js
    assert 'fields.toggle.addEventListener("click", controller.toggleHistory)' in history_js
    assert 'fields.input.addEventListener("focus", controller.show)' not in history_js


def test_ble_auth_key_history_limits_and_deduplicates_values():
    persistence = (ROOT / "web" / "persistence.mjs").read_text(encoding="utf-8")

    assert "const BLE_AUTH_KEY_HISTORY_LIMIT = 12" in persistence
    assert "new Set(values.map" in persistence
    assert "new Set((values || [])" in persistence


def test_shared_ble_cards_reuse_plaintext_history_and_persist_connection_fields():
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    shared_ble = (ROOT / "web" / "shared-ble-connection.mjs").read_text(encoding="utf-8")
    persistence = (ROOT / "web" / "persistence.mjs").read_text(encoding="utf-8")

    assert index_html.count('data-shared-ble-auth type="text"') == 2
    assert index_html.count("data-shared-ble-auth-history-toggle") == 2
    assert index_html.count("data-shared-ble-auth-history class=") == 2
    assert "bindBleAuthKeyHistory" in shared_ble
    assert "readSharedBleConnection" in shared_ble
    assert "writeSharedBleConnection(values)" in shared_ble
    assert "protocolAutomationSharedBleSessionV1" in shared_ble
    assert 'postJson("/api/ble/status", { sessionId })' in shared_ble
    assert "protocolAutomationSharedBleConnectionV1" in persistence
    assert "authKey: String(value.authKey" in persistence
