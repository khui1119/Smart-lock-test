"""Session adapters for cloud-validated requests sent by the bound local executor."""
from types import SimpleNamespace
import time
import threading
from uuid import uuid4

import mqtt_protocol as protocol
from automation import mqtt_runtime


class BridgeBatchSession:
    execution_location = 'bridge'

    def __init__(self, request, rpc):
        self.rpc = rpc
        self.ready = rpc({'action': 'batch/start', 'request': request})
        self.local_id = self.ready['sessionId']
        self.session_id = uuid4().hex
        self.closed = False

    def execute(self, request, message, *, reply_topic=None):
        result = self.rpc({'action': 'batch/run', 'sessionId': self.local_id, 'request': request,
                           'message': {'topic': message.topic, 'payload': message.payload}, 'replyTopic': reply_topic})
        return {**result, 'mqttSessionId': self.session_id, 'executionLocation': 'bridge'}

    def execute_concurrent(self, request, messages):
        result = self.rpc({'action': 'batch/concurrent', 'sessionId': self.local_id, 'request': request,
                           'messages': [{'topic': message.topic, 'payload': message.payload} for message in messages]})
        return {**result, 'mqttSessionId': self.session_id, 'executionLocation': 'bridge'}

    def stop(self):
        if not self.closed:
            self.closed = True
            try:
                self.rpc({'action': 'batch/stop', 'sessionId': self.local_id})
            except Exception:
                # A disconnected executor cannot receive cleanup; it closes sessions when its loop exits.
                pass


def start_bridge_batch(request, rpc):
    session = BridgeBatchSession(request, rpc)
    with mqtt_runtime.MQTT_BATCH_SESSIONS_LOCK:
        mqtt_runtime.MQTT_BATCH_SESSIONS[session.session_id] = session
    return {**session.ready, 'sessionId': session.session_id, 'executionLocation': 'bridge'}


class BridgeListenSession:
    execution_location = 'bridge'

    def __init__(self, request, rpc, *, event_drafts=None, authorize_reply=None):
        self.rpc = rpc
        self.event_drafts = event_drafts or []
        self.authorize_reply = authorize_reply
        self.device_uuid = str(request.get('uuid') or '')
        self.reply_enabled = request.get('replyToEvents') is True
        self.seen_events = set()
        topics = list(dict.fromkeys(row['listenTopic'] for row in self.event_drafts)) or [request.get('topic') or protocol.EVENT_TOPIC]
        transport_request = {key: request[key] for key in ('broker', 'uuid', 'topic', 'timeout') if key in request}
        result = rpc({'action': 'listen/start', 'request': transport_request, 'topics': topics})
        self.local_id = result['sessionId']
        self.session_id = uuid4().hex
        self.topic = result['listenTopic']
        self.events = result.get('events', [])
        self.started = time.time()
        self.closed = False
        self._poll_lock = threading.Lock()

    def poll(self):
        with self._poll_lock:
            if self.closed:
                return []
            result = self.rpc({'action': 'listen/poll', 'sessionId': self.local_id})
            self.events = result.get('events', [])
            messages = result.get('received', [])
            if not self.event_drafts:
                return messages
            from automation.imported_mqtt_events import handle_event
            def publish(topic, payload, **kwargs):
                if self.closed:
                    raise ValueError('监听已停止，未发送平台回复')
                if self.authorize_reply:
                    self.authorize_reply()
                response = self.rpc({'action': 'listen/publish', 'sessionId': self.local_id, 'topic': topic, 'payload': payload})
                return SimpleNamespace(rc=response.get('rc', 1))
            checked = [handle_event(row, self.event_drafts, self.device_uuid, self.reply_enabled, publish, self.seen_events)
                       for row in messages]
            return [row for row in checked if row is not None]

    def stop(self):
        if not self.closed:
            self.closed = True
            with self._poll_lock:
                try:
                    self.rpc({'action': 'listen/stop', 'sessionId': self.local_id})
                except Exception:
                    pass
