from types import SimpleNamespace

import pytest

from automation import mqtt_service
from automation.cloud_hub import HubError, HubHandler


@pytest.mark.parametrize("code", [101, 113, 10051, 10065])
@pytest.mark.parametrize("path,method", [
    ("/api/mqtt/session/start", "start_mqtt_batch_session"),
    ("/api/listen", "run_mqtt_listen"),
    ("/api/listen/start", "start_listen_session"),
])
def test_cloud_network_error_explains_execution_host(monkeypatch, code, path, method):
    def fail(*args, **kwargs):
        raise OSError(code, "No route to host")

    monkeypatch.setattr(mqtt_service, "import_paho", lambda: None)
    monkeypatch.setattr(mqtt_service, method, fail)
    with pytest.raises(HubError) as error:
        HubHandler.cloud_mqtt_api(SimpleNamespace(), 1, path, {
            "broker": {"host": "192.168.10.137", "port": 1883, "password": "secret-password"},
        })
    message = str(error.value)
    assert "192.168.10.137:1883" in message
    assert "云服务器" in message
    assert "VPN/路由" in message
    assert str(code) in message
    assert "secret-password" not in message


def test_other_cloud_errors_keep_original_meaning(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("参数无效")

    monkeypatch.setattr(mqtt_service, "run_mqtt_listen", fail)
    with pytest.raises(HubError, match="^参数无效$"):
        HubHandler.cloud_mqtt_api(SimpleNamespace(), 1, "/api/listen", {})
