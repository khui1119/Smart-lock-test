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
