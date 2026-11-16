"""Read the Windows executor LAN and probe a candidate; never change an adapter."""
import ctypes
import ipaddress
import json
import os
import random
import socket
import subprocess


def adapter_snapshot():
    if os.name != 'nt':
        raise ValueError('请连接 Windows 本地设备桥获取测试电脑的网络，不能使用服务器网卡')
    script = r'''
$ErrorActionPreference='Stop'
$rows = @(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | ForEach-Object {
  $config = $_
  foreach ($ip in $config.IPv4Address) {
    [pscustomobject]@{ ip=$ip.IPAddress; prefix=$ip.PrefixLength;
      gateway=$config.IPv4DefaultGateway.NextHop;
      dns=@(($config.DNSServer | Where-Object AddressFamily -eq 2).ServerAddresses);
      occupied=@((Get-NetNeighbor -InterfaceIndex $config.InterfaceIndex -AddressFamily IPv4 |
        Where-Object { $_.State -notin @('Unreachable','Incomplete') }).IPAddress) }
  }
})
ConvertTo-Json -InputObject $rows -Depth 4 -Compress
'''
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                            capture_output=True, text=True, timeout=30,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise ValueError('读取本机网卡失败，未生成静态网络请求')
    return json.loads(result.stdout)


def address_in_use(address, source):
    """ARP answers detect hosts even when ICMP echo is blocked. Errors fail closed."""
    ping = subprocess.run(['ping.exe', '-n', '1', '-w', '400', address],
                          capture_output=True, timeout=3,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if ping.returncode == 0:
        return True
    target = int.from_bytes(socket.inet_aton(address), 'little')
    origin = int.from_bytes(socket.inet_aton(source), 'little')
    mac, length = (ctypes.c_ubyte * 8)(), ctypes.c_ulong(8)
    status = ctypes.windll.iphlpapi.SendARP(target, origin, mac, ctypes.byref(length))
    if status == 0:
        return True
    if status != 67:  # ERROR_BAD_NET_NAME: no ARP reply; other failures aren't vacancy evidence.
        raise ValueError('ARP 地址探测失败，不能确认候选地址；未发送修改请求')
    return False


def static_network_settings(host=''):
    rows = adapter_snapshot()
    local = [row for row in rows if row['ip'] == host]
    if local:
        rows = local
    if len(rows) != 1:
        raise ValueError('本机有多个可用网络或没有默认网关，请在连接设置选择对应的本机局域网 IP')
    row = rows[0]
    interface = ipaddress.IPv4Interface(f"{row['ip']}/{row['prefix']}")
    network = interface.network
    gateway = ipaddress.IPv4Address(row['gateway'])
    if gateway not in network or interface.ip.is_loopback or interface.ip.is_link_local or network.num_addresses < 4:
        raise ValueError('本机 IPv4 网段或网关不可用于设备静态网络测试')
    dns = next((str(ipaddress.IPv4Address(value)) for value in row.get('dns', []) if ':' not in value), None)
    if not dns:
        raise ValueError('当前网卡没有 IPv4 DNS，未生成静态网络请求')
    excluded = set(row.get('occupied', [])) | {str(interface.ip), str(gateway)}
    # Bounded probes, rather than a whole-LAN scan; randomize across simultaneous users.
    offsets = random.SystemRandom().sample(range(1, network.num_addresses - 1), min(16, network.num_addresses - 2))
    for offset in offsets:
        candidate = str(network.network_address + offset)
        if candidate not in excluded and not address_in_use(candidate, str(interface.ip)):
            return {'ip': candidate, 'mask': str(network.netmask), 'gateway': str(gateway), 'dns': dns}
    raise ValueError('候选地址均占用或无法确认，请检查网段；未发送修改请求')
