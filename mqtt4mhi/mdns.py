"""Discovery by mDNS: WF-RAC modules announce themselves as `_beaver._tcp.local.`.

The listener reports each module that announces itself (at start, after a
power cut, after an IP change) and every module that answers a query. Each
one is asked for its device info first, which also proves it is a WF-RAC
module. Needs multicast to reach the container (`network_mode: host`).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import threading
import time
from typing import Any, Callable

from .discovery import DeviceDiscovery

_LOG = logging.getLogger(__name__)

SERVICE_TYPE = '_beaver._tcp.local.'
DEFAULT_PORT = 51443
# How long a service is resolved (address and port) before it is given up.
RESOLVE_TIMEOUT_MS = 3000
# A module announced again within this time is not asked for its device info again ...
REPROBE_SECONDS = 60
# ... unless a query was sent less than this long ago.
FORCE_SECONDS = 30


class MdnsDiscovery:
    """Listens for WF-RAC announcements; `on_found` gets one scan result per module.

    zeroconf calls the handler on its own event loop, which must not block:
    resolving and probing run on this class's own thread, one at a time.
    """

    def __init__(self, prober: DeviceDiscovery, on_found: Callable[[dict[str, Any]], None]) -> None:
        self._prober = prober
        self._on_found = on_found
        self._lock = threading.Lock()
        self._zc = None
        self._browser = None
        self._executor: ThreadPoolExecutor | None = None
        self._probed: dict[str, float] = {}      # 'host:port' -> time of the last probe
        self._known: dict[str, tuple[str, int]] = {}  # service name -> (host, port)
        self._force_until = 0.0

    @property
    def running(self) -> bool:
        return self._zc is not None

    def start(self) -> None:
        with self._lock:
            if self._zc is not None:
                return
            from zeroconf import IPVersion, Zeroconf
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mqtt4mhi-mdns')
            self._zc = Zeroconf(ip_version=IPVersion.V4Only)
            self._browser = self._new_browser()
            _LOG.info('Listening for mDNS announcements %s', SERVICE_TYPE)

    def query(self) -> None:
        """Ask the network for all modules now; answers in the next FORCE_SECONDS are probed again."""
        self.start()
        with self._lock:
            if self._zc is None:
                return
            self._force_until = time.time() + FORCE_SECONDS
            # A new browser sends a fresh query; modules it already knows answer from the cache
            # without a new event, so they are probed directly.
            if self._browser is not None:
                self._browser.cancel()
            self._browser = self._new_browser()
            known = list(self._known.values())
        for host, port in known:
            self._submit(self._probe, host, port, True)
        _LOG.debug('mDNS query sent for %s', SERVICE_TYPE)

    def close(self) -> None:
        with self._lock:
            browser, zc, executor = self._browser, self._zc, self._executor
            self._browser = self._zc = self._executor = None
            self._probed.clear()
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)
        if browser is not None:
            try:
                browser.cancel()
            except Exception as exc:
                _LOG.debug('mDNS browser cancel failed: %s', exc)
        if zc is not None:
            try:
                zc.close()
            except Exception as exc:
                _LOG.debug('mDNS close failed: %s', exc)
            _LOG.info('Stopped listening for mDNS announcements')

    # ── internals ─────────────────────────────────────────────────────────

    def _new_browser(self):
        from zeroconf import ServiceBrowser
        return ServiceBrowser(self._zc, SERVICE_TYPE, handlers=[self._on_change])

    def _on_change(self, zeroconf, service_type: str, name: str, state_change) -> None:
        # Runs on zeroconf's event loop: hand over, never wait here.
        if state_change.name in ('Added', 'Updated'):
            self._submit(self._resolve, service_type, name)

    def _submit(self, fn, *args) -> None:
        executor = self._executor
        if executor is None:
            return  # closed meanwhile
        try:
            executor.submit(self._logged, fn, *args)
        except RuntimeError:
            pass  # shut down between the check and submit

    @staticmethod
    def _logged(fn, *args) -> None:
        try:
            fn(*args)
        except Exception as exc:
            _LOG.warning('mDNS discovery failed: %s', exc)

    def _resolve(self, service_type: str, name: str) -> None:
        zc = self._zc
        if zc is None:
            return
        info = zc.get_service_info(service_type, name, timeout=RESOLVE_TIMEOUT_MS)
        if info is None:
            _LOG.debug('mDNS service %s could not be resolved', name)
            return
        from zeroconf import IPVersion
        addresses = info.parsed_addresses(IPVersion.V4Only)
        if not addresses:
            _LOG.debug('mDNS announcement %s without IPv4 address, ignored', name)
            return
        # The port is fixed in the firmware; some announcements carry none.
        port = info.port or DEFAULT_PORT
        self._known[name] = (addresses[0], port)
        self._probe(addresses[0], port, False)

    def _probe(self, host: str, port: int, force: bool) -> None:
        now = time.time()
        key = f'{host}:{port}'
        last = self._probed.get(key)
        self._probed[key] = now
        if not force and now >= self._force_until and last is not None and now - last < REPROBE_SECONDS:
            return
        _LOG.debug('mDNS: module at %s:%s', host, port)
        found = self._prober.probe(host, port)
        if found and self._zc is not None:
            self._on_found(found)
