"""MQTT I/O on the authenticated Windows executor; business validation stays on the hub."""
import threading

import mqtt_protocol as protocol
from automation import mqtt_runtime, mqtt_service
_LOCK = threading.RLock()
_BATCHES = set()
_LISTENERS = set()


def _message(value):
    if not isinstance(value, dict) or not isinstance(value.get('topic'), str) or not value['topic']:
        raise ValueError('MQTT 传输缺少 Topic')
    if not isinstance(value.get('payload'), dict):
        raise ValueError('MQTT 传输报文必须是对象')
    return protocol.MqttMessage(value['topic'], value['payload'])


def _owned(session_id, sessions):
    with _LOCK:
        if not session_id or session_id not in sessions:
            raise ValueError('本机 MQTT 会话不存在或已停止，请重新开始测试')


def bridge_transport(body):
    action = body.get('action')
    request = body.get('request') or {}
    if not isinstance(request, dict):
        raise ValueError('MQTT 传输参数必须是对象')
    if action == 'mqtt/addresses':
        from automation.embedded_mqtt_broker import EmbeddedBrokerManager
        return {'ok': True, 'addresses': EmbeddedBrokerManager.lan_addresses()}
    if action == 'batch/start':
        result = mqtt_runtime.start_mqtt_batch_session(request, mqtt_service.import_paho())
        with _LOCK:
            _BATCHES.add(result['sessionId'])
        return result
    if action in ('batch/run', 'batch/concurrent', 'batch/stop'):
        session_id = str(body.get('sessionId') or '')
        _owned(session_id, _BATCHES)
        if action == 'batch/stop':
            result = mqtt_runtime.stop_mqtt_batch_session({'sessionId': session_id})
            with _LOCK:
                _BATCHES.discard(session_id)
            return result
        request = {**request, 'mqttSessionId': session_id}
        if action == 'batch/run':
            return mqtt_runtime.run_mqtt_case(request, _message(body.get('message')), mqtt_service.import_paho(),
                                              reply_topic=body.get('replyTopic'))
        messages = body.get('messages')
        if not isinstance(messages, list) or not messages:
            raise ValueError('MQTT 并发传输缺少请求')
        return mqtt_runtime.run_mqtt_concurrent_queries(request, [_message(row) for row in messages], mqtt_service.import_paho())
    if action == 'listen/once':
        return mqtt_service.run_mqtt_listen(request)
    if action == 'listen/start':
        topics = body.get('topics')
        if not isinstance(topics, list) or not topics or any(not isinstance(topic, str) or not topic for topic in topics):
            raise ValueError('监听 Topic 无效')
        session = mqtt_service.ListenSession(request, topics=topics)
        with mqtt_service.LISTEN_SESSIONS_LOCK:
            mqtt_service.LISTEN_SESSIONS[session.session_id] = session
        with _LOCK:
            _LISTENERS.add(session.session_id)
        return {'ok': True, 'sessionId': session.session_id, 'listenTopic': session.topic, 'events': session.events}
    if action in ('listen/poll', 'listen/publish', 'listen/stop'):
        session_id = str(body.get('sessionId') or '')
        _owned(session_id, _LISTENERS)
        if action == 'listen/stop':
            result = mqtt_service.stop_listen_session({'sessionId': session_id})
            with _LOCK:
                _LISTENERS.discard(session_id)
            return result
        if action == 'listen/poll':
            return mqtt_service.poll_listen_session({'sessionId': session_id})
        topic, payload = body.get('topic'), body.get('payload')
        if not isinstance(topic, str) or not topic or not isinstance(payload, str):
            raise ValueError('MQTT 回复缺少 Topic 或报文')
        with mqtt_service.LISTEN_SESSIONS_LOCK:
            session = mqtt_service.LISTEN_SESSIONS.get(session_id)
        if session is None:
            raise ValueError('本机监听会话已停止')
        info = session.client.publish(topic, payload, qos=0, retain=False)
        return {'ok': True, 'rc': int(info.rc)}
    raise ValueError('不支持的 MQTT 传输操作')


def stop_bridge_transports():
    with _LOCK:
        batches, listeners = list(_BATCHES), list(_LISTENERS)
        _BATCHES.clear()
        _LISTENERS.clear()
    for session_id in batches:
        mqtt_runtime.stop_mqtt_batch_session({'sessionId': session_id})
    for session_id in listeners:
        try:
            mqtt_service.stop_listen_session({'sessionId': session_id})
        except OSError:
            # Continue closing other sessions if one broker disconnected during shutdown.
            pass
