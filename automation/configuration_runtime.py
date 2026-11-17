"""Runtime values for configuration tests; never use a document's broker address."""
from copy import deepcopy
import ipaddress


def local_mqtt_endpoint(broker, *, addresses=None):
    from automation.embedded_mqtt_broker import EmbeddedBrokerManager
    addresses = EmbeddedBrokerManager.lan_addresses() if addresses is None else addresses
    host = str(broker.get('host') or '').strip()
    if host in ('localhost', '127.0.0.1', '::1'):
        if len(addresses) != 1:
            raise ValueError('请选择本机供设备连接的局域网 IP；不能向设备发送回环地址或猜测多网卡地址')
        host = addresses[0]
    if host not in addresses:
        raise ValueError('MQTT 配置测试需要连接本机 Broker，请在连接设置中选择本机局域网 IP')
    address = ipaddress.ip_address(host)
    if address.is_loopback or address.is_unspecified or address.is_link_local:
        raise ValueError('设备 MQTT 地址必须是本机可达的局域网地址')
    port = broker.get('port', 1883)
    if isinstance(port, bool):
        raise ValueError('MQTT 端口无效')
    try:
        port = int(port)
    except (TypeError, ValueError) as exc:
        raise ValueError('MQTT 端口无效') from exc
    if not 1 <= port <= 65535:
        raise ValueError('MQTT 端口无效')
    return host, port


def configuration_request(payload, draft, request, network_provider=None, mqtt_addresses_provider=None):
    result = deepcopy(payload)
    if draft.get('expectedStatus') not in ('success', 'OK'):
        return result
    if draft.get('configurationTest', {}).get('runtimeNetwork'):
        from automation.local_network import static_network_settings
        markers = {field: '{{localNetwork.' + field + '}}' for field in ('ip', 'mask', 'gateway', 'dns')}
        net = result.get('data', {}).get('net') if isinstance(result.get('data'), dict) else None
        if not isinstance(net, dict) or net.get('dhcp') != 1 or any(net.get(field) != marker for field, marker in markers.items()):
            raise ValueError('动态网络用例字段已被修改，请重新生成完整静态网络用例')
        network = (network_provider or static_network_settings)((request.get('broker') or {}).get('host', ''))
        for field in markers:
            net[field] = str(ipaddress.IPv4Address(network[field]))
    mqtt = result.get('data', {}).get('mqtt') if isinstance(result.get('data'), dict) else None
    if not isinstance(mqtt, dict):
        return result
    broker = request.get('broker') or {}
    if set(mqtt) & {'addr', 'address', 'host', 'ip', 'port'}:
        addresses = mqtt_addresses_provider() if mqtt_addresses_provider else None
        host, port = local_mqtt_endpoint(broker, addresses=addresses)
        for field in set(mqtt) & {'addr', 'address', 'host', 'ip', 'port'}:
            mqtt[field] = port if field == 'port' else host if field in ('host', 'ip') else f'mqtt://{host}:{port}'
    for field in ('username', 'password'):
        if field in mqtt and mqtt[field] != (broker.get(field) or ''):
            raise ValueError('MQTT 账号或密码用例与当前连接不一致，可能导致断连；请先调整用例')
    return result
