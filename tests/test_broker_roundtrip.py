import json
import queue
import time

import pytest

from mqtt_protocol import cmd_request, event_reply, mqtt_config_from_env


pytestmark = pytest.mark.integration


def test_real_broker_command_publish_and_reply_topic_shape():
    config = mqtt_config_from_env()
    if not config["host"]:
        pytest.skip("set MQTT_HOST to run real broker integration tests")

    mqtt = pytest.importorskip("paho.mqtt.client")
    received: queue.Queue[tuple[str, dict]] = queue.Queue()
    device_uuid = "device-000001"
    request = cmd_request("getConfig", device_uuid)
    reply = event_reply("connect", device_uuid, "serial-from-device")

    def on_message(client, userdata, message):
        received.put((message.topic, json.loads(message.payload.decode("utf-8"))))

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=config["client_id"])
    if config["username"]:
        client.username_pw_set(config["username"], config["password"])
    client.on_message = on_message
    client.connect(config["host"], config["port"], keepalive=30)
    client.loop_start()
    try:
        client.subscribe([(request.topic, 0), (reply.topic, 0)])
        time.sleep(0.2)
        assert client.publish(request.topic, request.json(), qos=0).rc == mqtt.MQTT_ERR_SUCCESS
        assert client.publish(reply.topic, reply.json(), qos=0).rc == mqtt.MQTT_ERR_SUCCESS

        topics = {received.get(timeout=5)[0] for _ in range(2)}
        assert request.topic in topics
        assert reply.topic in topics
    finally:
        client.loop_stop()
        client.disconnect()
