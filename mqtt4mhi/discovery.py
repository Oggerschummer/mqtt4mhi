from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from ipaddress import ip_network, IPv4Network
import logging
import re
import socket
import threading
import time
from typing import Any

from .config import DiscoveryConfig

_LOG = logging.getLogger(__name__)


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r'[^a-z0-9]+', '_', value)
    return value.strip('_') or 'mhi_wfrac'


class DeviceDiscovery:
    def __init__(self, cfg: DiscoveryConfig, timeout: int, stop: threading.Event | None = None) -> None:
        self.cfg = cfg
        self.timeout = timeout
        # Set to end a running scan early (shutdown): queued probes are dropped,
        # running ones finish within their timeouts.
        self.stop = stop or threading.Event()

    @staticmethod
    def _local_subnets_stdlib() -> list[str]:
        """Return local IPv4 subnets using only stdlib (socket + struct).

        Works on Linux, macOS and Windows without any third-party packages.
        On Linux it reads /proc/net/if_inet6 is skipped; IPv4 addresses are
        read from `socket.getaddrinfo` on each interface name obtained via
        `socket.if_nameindex()` where available, with a POSIX ioctl fallback.
        """
        import struct
        import fcntl

        SIOCGIFADDR    = 0x8915  # get PA address
        SIOCGIFNETMASK = 0x891B  # get network PA mask
        IFNAMSIZ = 16

        def _ioctl_ipv4(ifname: str, sioc: int) -> str | None:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                ifreq = struct.pack('256s', ifname[:IFNAMSIZ - 1].encode())
                res = fcntl.ioctl(s.fileno(), sioc, ifreq)
                s.close()
                return socket.inet_ntoa(res[20:24])
            except Exception:
                return None

        seen: list[str] = []
        try:
            # Python 3.8+ on POSIX
            ifaces = [name for _, name in socket.if_nameindex()]
        except AttributeError:
            ifaces = []

        for iface in ifaces:
            addr = _ioctl_ipv4(iface, SIOCGIFADDR)
            mask = _ioctl_ipv4(iface, SIOCGIFNETMASK)
            if not addr or not mask:
                continue
            if addr.startswith('127.') or addr.startswith('169.254.'):
                continue
            net = str(IPv4Network(f'{addr}/{mask}', strict=False))
            if net not in seen:
                seen.append(net)
        return seen

    @staticmethod
    def _auto_subnets() -> list[str]:
        """Derive subnets from local interface addresses (no third-party deps)."""
        try:
            seen = DeviceDiscovery._local_subnets_stdlib()
            if seen:
                _LOG.info('Auto-detected subnets: %s', seen)
                return seen
            _LOG.warning('Auto-subnet detection found no usable interfaces; using 192.168.0.0/24')
            return ['192.168.0.0/24']
        except Exception as exc:
            _LOG.warning('Auto-subnet detection failed (%s); falling back to 192.168.0.0/24', exc)
            return ['192.168.0.0/24']

    def scan(self) -> list[dict[str, Any]]:
        subnets = self.cfg.scan_subnets or self._auto_subnets()
        hosts = []
        for subnet in subnets:
            net = ip_network(subnet, strict=False)
            for ip in net.hosts():
                hosts.append(str(ip))
        found = []
        _LOG.info('Preparing discovery scan across %s host(s) in %s', len(hosts), subnets)
        pool = ThreadPoolExecutor(max_workers=64, thread_name_prefix='mqtt4mhi-scan')
        try:
            futures = {pool.submit(self._probe_host, host): host for host in hosts}
            for fut in as_completed(futures):
                if self.stop.is_set():
                    break
                result = fut.result()
                if result:
                    found.append(result)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        if self.stop.is_set():
            _LOG.info('Discovery scan stopped early: %s WF-RAC candidate(s) found so far', len(found))
        else:
            _LOG.info('Discovery scan complete: %s WF-RAC candidate(s) found', len(found))
        return found

    def _probe_host(self, host: str) -> dict[str, Any] | None:
        for port in self.cfg.scan_ports:
            if self.stop.is_set():
                return None
            if not self._is_open(host, port):
                continue
            _LOG.debug('Port open at %s:%s - probing getDeviceInfo', host, port)
            found = self.probe(host, port)
            if found:
                return found
        return None

    def probe(self, host: str, port: int) -> dict[str, Any] | None:
        """Ask host:port for its device info; a scan result when it is a WF-RAC module, else None."""
        aircon_id = self._probe_device_info(host, port)
        if not aircon_id:
            # Something else listens on this port: not a WF-RAC module.
            _LOG.info('%s:%s gave no airconId to getDeviceInfo (no answer or not a WF-RAC); ignored', host, port)
            return None
        _LOG.info('WF-RAC detected at %s:%s  airconId=%s', host, port, aircon_id)
        return {
            'id': slugify(f'wfrac_{host}'),
            'name': f'WF-RAC {host}',
            'ip': host,
            'port': port,
            'device_id': aircon_id,
            'operator_id': '',
            'manufacturer': 'Mitsubishi Heavy Industries',
            'model': 'WF-RAC',
            'discovered': True,
            'adopted': False,
            'unlinked': False,
        }

    def _probe_device_info(self, host: str, port: int) -> str:
        import requests
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

        body = {
            'apiVer': '1.0',
            'command': 'getDeviceInfo',
            'deviceId': 'probe',
            'operatorId': 'probe',
            'timestamp': int(time.time()),
        }
        for proto in ('https', 'http'):
            url = f'{proto}://{host}:{port}/beaver/command/getDeviceInfo'
            try:
                # Connect fast (port already known open), but give the module
                # the normal command timeout to answer: WF-RAC-HTTPS 025/200
                # needs more than the 1.5 s connect timeout.
                resp = requests.post(url, json=body,
                                     timeout=(self.cfg.connect_timeout_seconds,
                                              max(float(self.timeout), self.cfg.connect_timeout_seconds)),
                                     verify=False, allow_redirects=False)
                data = resp.json()
                return data.get('contents', {}).get('airconId', '')
            except Exception as exc:
                _LOG.debug('getDeviceInfo probe %s failed: %s', url, exc)
        return ''

    def _is_open(self, host: str, port: int) -> bool:
        try:
            with socket.create_connection((host, port), timeout=self.cfg.connect_timeout_seconds):
                return True
        except Exception:
            return False
