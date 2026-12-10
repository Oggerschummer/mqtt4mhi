"""
WF-RAC local protocol implementation.

Protocol references:
  [1] https://community.home-assistant.io/t/mitsubishi-wifi-module-wf-rac-smart-m-air/411025
  [2] https://forum.iobroker.net/assets/uploads/files/1671273723273-mitsubishi-wf-rac.txt
  [4] https://github.com/KRomstedt/wfrac

Endpoint:   HTTPS POST https://<ip>:51443/beaver/command/<cmd>
            (self-signed TLS cert, verify=False is required)
Body:       {"apiVer":"1.0","command":"...","deviceId":"...","operatorId":"...","timestamp":<unix>}

Account management V2 (module firmware from November 2026, e.g. WF-RAC 010/142,
WF-RAC-HTTPS 033/222, WCBN4612L 054/999):
  setAirconStat / updateAccountInfo / deleteAccountInfo use apiVer "2.0" and the
  unit's MAC as operatorId (and as accountId). setAirconStat additionally carries
  a top-level "opemode": 0 (local). Read commands stay at apiVer "1.0" with the
  client's own operatorId. Old-format writes are refused with result 20
  (WF-RAC-HTTPS: result 2 on setAirconStat).

setAirconStat contents MUST contain:
  { "airconId": "<hardware MAC>", "airconStat": "<b64-of-cmd+rcv>" }

airconStat byte layout (after b64 decode, offset = arr[18]*4 + 21):
  c[0]  model number (& 0x7F)
  c[2]  power (bit0=running, bit1=always1), mode (bits3-5 & 0x3C), vaneUD msb (bits 6-7)
  c[3]  fan (bits0-3 & 0x0F), vaneUD lsb (bits4-7 & 0xF0)
  c[4]  preset temp * 2
  c[6]  error code (& 0x7F)
  c[10] vacant (bit0)
  c[11] vane LR position (bits0-4)
  c[12] vane LR enable (bits0-1), 3D auto (bits2-3)

Value segment (c+19 to end-2): 4-byte blocks [tag, marker, b2, b3]
  80 20 xx --  indoor  temp, xx (unsigned) indexes _INDOOR_TEMP
  80 10 xx --  outdoor temp, xx (unsigned) indexes _OUTDOOR_TEMP
  94 10 lo hi  electric value, (hi << 8 | lo) * 0.25
  Order and number of blocks vary by unit; other tags are ignored.
"""
from __future__ import annotations

import base64
import logging
import threading
import time
from typing import Any

import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_LOG = logging.getLogger(__name__)
API_VERSION = '1.0'
API_VERSION_V2 = '2.0'

ACCOUNT_V1 = 'v1'
ACCOUNT_V2 = 'v2'
# No account on the unit: WF-RAC-HTTPS 025/200 refuses updateAccountInfo
# (result 2, V1 and V2) and accepts setAirconStat only with operatorId "aws".
ACCOUNT_AWS = 'aws'
AWS_OPERATOR_ID = 'aws'
# Commands that move to the V2 envelope; everything else stays V1.
V2_COMMANDS = frozenset({'setAirconStat', 'updateAccountInfo', 'deleteAccountInfo'})
# Registration answers that can mean "wrong account format" (10 = internal error,
# 20 = update required). 1/11/12 are the write lock and say nothing about it.
FORMAT_REFUSALS = frozenset({10, 20})
# setAirconStat answers that mean "not accepted under this account": 2 is an
# unknown operatorId (also how WF-RAC-HTTPS 033/222 refuses the V1 format),
# 20 is how other V2 firmware refuses it.
WRITE_REFUSALS = frozenset({2, 20})

# Firmware rule as applied by the official app (per unit, from the versions in
# the getAirconStat answer).
_ZT_MODEL_NR = 3
# Setpoint range accepted for commands (matches the published discovery range).
SETPOINT_MIN = 18.0
SETPOINT_MAX = 30.0
_ZT_WIRELESS_V2_MIN = 40
_MCU_V2_RANGES = ((140, 199), (220, 299))

# ── Temperature lookup tables ─────────────────────────────────────────────────
# The lookup tables, _crc16_ccitt and the airconStat encoding (build_update) are derived from
# jeatheak/Mitsubishi-WF-RAC-Integration (MIT, Copyright (c) 2022 jeatheak, (c) 2026 blues-sechseck);
# see THIRD-PARTY-NOTICES.md in the repository root.

_INDOOR_TEMP = [
    -30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,-30.0,
    -29.0,-28.0,-27.0,-26.0,-25.0,-24.0,-23.0,-22.5,-22.0,-21.0,-20.0,-19.5,-19.0,-18.0,-17.5,-17.0,
    -16.5,-16.0,-15.0,-14.5,-14.0,-13.5,-13.0,-12.5,-12.0,-11.5,-11.0,-10.5,-10.0,-9.5,-9.0,-8.6,
    -8.3,-8.0,-7.5,-7.0,-6.5,-6.0,-5.6,-5.3,-5.0,-4.5,-4.0,-3.6,-3.3,-3.0,-2.6,-2.3,
    -2.0,-1.6,-1.3,-1.0,-0.5,0.0,0.3,0.6,1.0,1.3,1.6,2.0,2.3,2.6,3.0,3.2,
    3.5,3.7,4.0,4.3,4.6,5.0,5.3,5.6,6.0,6.3,6.6,7.0,7.2,7.5,7.7,8.0,
    8.3,8.6,9.0,9.2,9.5,9.7,10.0,10.3,10.6,11.0,11.2,11.5,11.7,12.0,12.3,12.6,
    13.0,13.2,13.5,13.7,14.0,14.2,14.5,14.7,15.0,15.3,15.6,16.0,16.2,16.5,16.7,17.0,
    17.2,17.5,17.7,18.0,18.2,18.5,18.7,19.0,19.2,19.5,19.7,20.0,20.2,20.5,20.7,21.0,
    21.2,21.5,21.7,22.0,22.2,22.5,22.7,23.0,23.2,23.5,23.7,24.0,24.2,24.5,24.7,25.0,
    25.2,25.5,25.7,26.0,26.2,26.5,26.7,27.0,27.2,27.5,27.7,28.0,28.2,28.5,28.7,29.0,
    29.2,29.5,29.7,30.0,30.2,30.5,30.7,31.0,31.3,31.6,32.0,32.2,32.5,32.7,33.0,33.2,
    33.5,33.7,34.0,34.2,34.5,34.7,35.0,35.3,35.6,36.0,36.2,36.5,36.7,37.0,37.2,37.5,
    37.7,38.0,38.3,38.6,39.0,39.2,39.5,39.7,40.0,40.3,40.6,41.0,41.2,41.5,41.7,42.0,
    42.3,42.6,43.0,43.2,43.5,43.7,44.0,44.3,44.6,45.0,45.3,45.6,46.0,46.2,46.5,46.7,
    47.0,47.3,47.6,48.0,48.3,48.6,49.0,49.3,49.6,50.0,50.3,50.6,51.0,51.3,51.6,52.0,
]

_OUTDOOR_TEMP = [
    -50.0,-50.0,-50.0,-50.0,-50.0,-48.9,-46.0,-44.0,-42.0,-41.0,-39.0,-38.0,-37.0,-36.0,-35.0,-34.0,
    -33.0,-32.0,-31.0,-30.0,-29.0,-28.5,-28.0,-27.0,-26.0,-25.5,-25.0,-24.0,-23.5,-23.0,-22.5,-22.0,
    -21.5,-21.0,-20.5,-20.0,-19.5,-19.0,-18.5,-18.0,-17.5,-17.0,-16.5,-16.0,-15.5,-15.0,-14.6,-14.3,
    -14.0,-13.5,-13.0,-12.6,-12.3,-12.0,-11.5,-11.0,-10.6,-10.3,-10.0,-9.6,-9.3,-9.0,-8.6,-8.3,
    -8.0,-7.6,-7.3,-7.0,-6.6,-6.3,-6.0,-5.6,-5.3,-5.0,-4.6,-4.3,-4.0,-3.7,-3.5,-3.2,
    -3.0,-2.6,-2.3,-2.0,-1.7,-1.5,-1.2,-1.0,-0.6,-0.3,0.0,0.2,0.5,0.7,1.0,1.3,
    1.6,2.0,2.2,2.5,2.7,3.0,3.2,3.5,3.7,4.0,4.2,4.5,4.7,5.0,5.2,5.5,
    5.7,6.0,6.2,6.5,6.7,7.0,7.2,7.5,7.7,8.0,8.2,8.5,8.7,9.0,9.2,9.5,
    9.7,10.0,10.2,10.5,10.7,11.0,11.2,11.5,11.7,12.0,12.2,12.5,12.7,13.0,13.2,13.5,
    13.7,14.0,14.2,14.4,14.6,14.8,15.0,15.2,15.5,15.7,16.0,16.2,16.5,16.7,17.0,17.2,
    17.5,17.7,18.0,18.2,18.5,18.7,19.0,19.2,19.4,19.6,19.8,20.0,20.2,20.5,20.7,21.0,
    21.2,21.5,21.7,22.0,22.2,22.5,22.7,23.0,23.2,23.5,23.7,24.0,24.2,24.5,24.7,25.0,
    25.2,25.5,25.7,26.0,26.2,26.5,26.7,27.0,27.2,27.5,27.7,28.0,28.2,28.5,28.7,29.0,
    29.2,29.5,29.7,30.0,30.2,30.5,30.7,31.0,31.3,31.6,32.0,32.2,32.5,32.7,33.0,33.2,
    33.5,33.7,34.0,34.3,34.6,35.0,35.2,35.5,35.7,36.0,36.3,36.6,37.0,37.2,37.5,37.7,
    38.0,38.3,38.6,39.0,39.3,39.6,40.0,40.3,40.6,41.0,41.3,41.6,42.0,42.3,42.6,43.0,
]

_MODE_MAP_READ  = {0x00:'auto', 0x08:'cool', 0x10:'heat', 0x0C:'fan_only', 0x04:'dry'}
_FAN_MAP_READ   = {0x07:'auto', 0x00:'quiet', 0x01:'low', 0x02:'medium',
                   0x06:'high', 0x0E:'high', 0x0F:'auto'}
# Values accepted on write and reported on read.
MODE_OPTIONS = ['auto', 'cool', 'heat', 'dry', 'fan_only']
HVAC_MODE_OPTIONS = ['off', *MODE_OPTIONS]
FAN_OPTIONS = ['auto', 'quiet', 'low', 'medium', 'high']
VANE_VERTICAL_OPTIONS = ['auto', 'high', 'up_mid', 'middle', 'down_mid']
VANE_HORIZONTAL_OPTIONS = ['auto', 'left', 'left_mid', 'center', 'right_mid', 'right', 'wide', 'spot']


def _crc16_ccitt(data: list[int]) -> int:
    crc = 0xFFFF
    for b in data:
        if b > 127:
            b = b - 256
        for i in range(8):
            z  = (crc >> 15) & 1
            z2 = (b >> (7 - i)) & 1
            crc = (crc << 1) & 0xFFFF
            if z2 ^ z:
                crc ^= 0x1021
    return crc & 0xFFFF


# ── WFRACClient ───────────────────────────────────────────────────────────────

class WFRACClient:
    def __init__(self, ip: str, port: int, device_id: str, operator_id: str, timeout: int,
                 account_mode: str = ACCOUNT_V1, mac: str = '') -> None:
        self.ip = ip
        self.port = port
        self.device_id = device_id
        self.operator_id = operator_id
        self.timeout = timeout
        self.account_mode = account_mode or ACCOUNT_V1
        self.mac = mac or ''
        self._method: str | None = None
        self._next_request_at: float = 0.0
        # The module handles one request at a time; serialise this client's
        # requests across threads (MQTT callback thread and poll loop).
        self._lock = threading.Lock()

    def _effective_mode(self, account_mode: str | None = None) -> str:
        """The format that can really be sent: V2 needs the MAC to put in it."""
        mode = account_mode or self.account_mode
        if mode == ACCOUNT_AWS:
            return ACCOUNT_AWS
        if mode == ACCOUNT_V2 and not self.mac:
            _LOG.warning('Account management V2 requested but MAC unknown; sending V1 format')
            return ACCOUNT_V1
        return mode

    def _post(self, command: str, contents: dict[str, Any] | None = None,
              account_mode: str | None = None) -> dict[str, Any]:
        mode = self._effective_mode(account_mode)
        v2 = command in V2_COMMANDS and mode == ACCOUNT_V2
        if v2:
            operator_id = self.mac
        elif command == 'setAirconStat' and mode == ACCOUNT_AWS:
            operator_id = AWS_OPERATOR_ID
        else:
            operator_id = self.operator_id
        body: dict[str, Any] = {
            'apiVer': API_VERSION_V2 if v2 else API_VERSION,
            'command': command,
            'deviceId': self.device_id,
            'operatorId': operator_id,
            'timestamp': int(time.time()),
        }
        if v2 and command == 'setAirconStat':
            body['opemode'] = 0
        if contents is not None:
            body['contents'] = contents
        with self._lock:
            return self._send(command, body)

    def _send(self, command: str, body: dict[str, Any]) -> dict[str, Any]:
        wait = self._next_request_at - time.time()
        if wait > 0:
            _LOG.debug('Rate-limiting: sleeping %.2fs before %s', wait, command)
            time.sleep(wait)
        with requests.Session() as session:
            session.headers.update({'Connection': 'close'})
            try:
                return self._send_via(session, command, body)
            finally:
                self._next_request_at = max(self._next_request_at, time.time() + 1.0)

    def _send_via(self, session: Any, command: str, body: dict[str, Any]) -> dict[str, Any]:
        last_exc: Exception | None = None
        for protocol in self._protocol_order():
            url = f'{protocol}://{self.ip}:{self.port}/beaver/command/{command}'
            _LOG.debug('POST %s  body=%s', url, body)
            try:
                resp = session.post(url, json=body, timeout=self.timeout,
                                    verify=False, allow_redirects=False)
                _LOG.debug('Response HTTP %s from %s: %s',
                          resp.status_code, command, resp.text[:500])
                resp.raise_for_status()
                result = resp.json()
                self._method = protocol
                if result.get('result', 0) != 0:
                    # WF-RAC-HTTPS answers getAirconStat with result 1 and a
                    # valid state for every operatorId; not worth a warning.
                    benign = (command == 'getAirconStat'
                              and (result.get('contents') or {}).get('airconStat'))
                    (_LOG.debug if benign else _LOG.warning)(
                        'Device non-zero result for %s: code=%s', command, result.get('result'))
                return result
            except requests.exceptions.ConnectionError as exc:
                _LOG.warning('%s connection error for %s: %s', protocol.upper(), command, exc)
                last_exc = exc
                continue
            except requests.exceptions.Timeout:
                _LOG.warning('%s timeout for %s after %ss', protocol.upper(), command, self.timeout)
                last_exc = Exception(f'{protocol} timeout')
                continue
            except Exception as exc:
                _LOG.warning('%s failed for %s: %s (%s)', protocol.upper(), command, exc, type(exc).__name__)
                last_exc = exc
                continue
        raise last_exc if last_exc else RuntimeError(f'no protocol tried for {command}')

    def _protocol_order(self) -> list[str]:
        if self._method:
            return [self._method]
        return ['https', 'http']

    def get_device_info(self) -> dict[str, Any]:
        return self._post('getDeviceInfo')

    def get_status(self) -> dict[str, Any]:
        raw = self._post('getAirconStat')
        contents = raw.get('contents', raw)
        _LOG.debug(
            'getAirconStat response: airconId=%s remoteList=%s numOfAccount=%s updatedBy=%s',
            contents.get('airconId'), contents.get('remoteList'),
            contents.get('numOfAccount'), contents.get('updatedBy'),
        )
        if not contents.get('airconStat'):
            _LOG.warning(
                'getAirconStat: no airconStat blob — device may not be ready '
                'or deviceId/operatorId mismatch'
            )
        return raw

    def _account_id(self, account_mode: str | None = None) -> str:
        return self.mac if self._effective_mode(account_mode) == ACCOUNT_V2 else self.operator_id

    def update_account(self, aircon_id: str, timezone: str = 'Europe/Berlin',
                       account_mode: str | None = None) -> dict[str, Any]:
        mode = self._effective_mode(account_mode)
        account_id = self._account_id(mode)
        _LOG.info('Registering accountId=%s on airconId=%s (account management %s)',
                  account_id, aircon_id, mode)
        return self._post('updateAccountInfo', contents={
            'accountId': account_id,
            'airconId':  aircon_id,
            'remote':    0,
            'timezone':  timezone,
        }, account_mode=mode)

    def register(self, aircon_id: str, timezone: str = 'Europe/Berlin') -> tuple[int | None, str, bool]:
        """Register in the configured format; on a format refusal try the other one once.

        Returns (result code, mode that was used last, fallback_used). When the
        other format is accepted the client stays on it.
        """
        first = self._effective_mode()
        if first == ACCOUNT_AWS:
            first = ACCOUNT_V1
        result = _result_code(self.update_account(aircon_id, timezone, account_mode=first))
        if result not in FORMAT_REFUSALS:
            return result, first, False
        other = ACCOUNT_V1 if first == ACCOUNT_V2 else ACCOUNT_V2
        if other == ACCOUNT_V2 and not self.mac:
            _LOG.warning('Registration refused with result %s; MAC unknown, cannot try V2', result)
            return result, first, False
        _LOG.info('Registration as %s refused with result %s; trying %s once', first, result, other)
        result2 = _result_code(self.update_account(aircon_id, timezone, account_mode=other))
        if result2 == 0:
            self.account_mode = other
            return result2, other, True
        return result, first, False

    def delete_account(self, aircon_id: str) -> dict[str, Any]:
        mode = self._effective_mode()
        account_id = self._account_id(mode)
        _LOG.info('Unregistering accountId=%s from airconId=%s (account management %s)',
                  account_id, aircon_id, mode)
        return self._post('deleteAccountInfo', contents={
            'accountId': account_id,
            'airconId':  aircon_id,
        }, account_mode=mode)

    def set_status(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send setAirconStat. payload MUST include airconId, airconStat."""
        _LOG.debug('setAirconStat contents: airconId=%s stat=%s…',
                  payload.get('airconId'), str(payload.get('airconStat', ''))[:20])
        return self._post('setAirconStat', contents=payload)


# ── Helpers ───────────────────────────────────────────────────────────────────

def extract_operator_id(raw: dict[str, Any]) -> str:
    contents = raw.get('contents', raw)
    remote_list = contents.get('remoteList', [])
    for entry in remote_list:
        if entry and entry.strip():
            _LOG.debug('Extracted operatorId from remoteList: %s', entry.strip())
            return entry.strip()
    _LOG.warning(
        'remoteList is empty — no operator registered; use updateAccountInfo to register one'
    )
    return ''


def extract_aircon_id(raw: dict[str, Any]) -> str:
    contents = raw.get('contents', raw)
    return contents.get('airconId', '')


def extract_mac(raw: dict[str, Any]) -> str:
    """MAC from a getDeviceInfo answer (macAddress), sent exactly as returned.

    Falls back to airconId, which carries the same string on known firmware.
    """
    contents = raw.get('contents', raw)
    mac = contents.get('macAddress') or contents.get('airconId') or ''
    return mac if isinstance(mac, str) else ''


def _result_code(raw: Any) -> int | None:
    if not isinstance(raw, dict):
        return None
    try:
        return int(raw.get('result'))
    except (TypeError, ValueError):
        return None


def result_code(raw: Any) -> int | None:
    return _result_code(raw)


def _section_ver(section: Any) -> str:
    if isinstance(section, dict):
        val = section.get('firmVer')
        return str(val) if val not in (None, '') else ''
    return ''


def extract_firmware(raw: dict[str, Any]) -> dict[str, str]:
    """firmType, wireless.firmVer and mcu.firmVer from a getAirconStat answer ('' if absent)."""
    contents = raw.get('contents', raw)
    firm_type = contents.get('firmType')
    return {
        'firm_type': str(firm_type) if firm_type else '',
        'wireless': _section_ver(contents.get('wireless')),
        'mcu': _section_ver(contents.get('mcu')),
    }


def _ver_num(value: str) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def account_mode_for(model_nr: int | None, firmware: dict[str, str]) -> str:
    """Account management the firmware calls for, as the official app decides it.

    ZT series (model 3): V2 from wireless 40. Others: V2 for MCU 140-199 / 220-299.
    Anything not readable as a number stays V1.
    """
    if model_nr == _ZT_MODEL_NR:
        wireless = _ver_num(firmware.get('wireless', ''))
        return ACCOUNT_V2 if wireless is not None and wireless >= _ZT_WIRELESS_V2_MIN else ACCOUNT_V1
    mcu = _ver_num(firmware.get('mcu', ''))
    if mcu is not None and any(lo <= mcu <= hi for lo, hi in _MCU_V2_RANGES):
        return ACCOUNT_V2
    return ACCOUNT_V1


# ── Decode ────────────────────────────────────────────────────────────────────

def _parse_aircon_stat(aircon_stat_b64: str) -> dict[str, Any]:
    data = base64.b64decode(aircon_stat_b64)
    arr  = list(data)
    _LOG.debug('airconStat raw bytes (%d): %s', len(arr), ' '.join(f'{b:02X}' for b in arr))

    if len(arr) < 22:
        _LOG.warning('airconStat blob too short (%d bytes)', len(arr))
        return {}

    start = arr[18] * 4 + 21
    if start + 18 > len(arr):
        _LOG.warning('airconStat: offset %d out of range (len %d)', start, len(arr))
        return {}

    c         = arr[start:start + 18]
    value_seg = arr[start + 19:len(arr) - 2] if start + 19 < len(arr) - 2 else []

    _LOG.debug('airconStat decode: start=%d c=%s value_seg_len=%d',
               start, ' '.join(f'{b:02X}' for b in c), len(value_seg))

    running  = bool(c[2] & 0x01) if len(c) > 2 else False
    mode_raw = c[2] & 0x3C if len(c) > 2 else 0
    mode     = _MODE_MAP_READ.get(mode_raw, 'auto')
    fan_raw  = c[3] & 0x0F if len(c) > 3 else 0x07
    fan      = _FAN_MAP_READ.get(fan_raw, 'auto')
    preset   = (c[4] / 2.0) if len(c) > 4 else 0.0

    if len(c) > 3:
        positions = {0x00: 'high', 0x10: 'up_mid', 0x20: 'middle', 0x30: 'down_mid'}
        if c[2] & 0xC0 == 0x40:
            vane_v = 'auto'
        else:
            vane_v = positions.get(c[3] & 0xF0, 'auto')
    else:
        vane_v = 'auto'

    if len(c) > 12:
        vlr_enable = c[12] & 0x03
        vlr_pos    = c[11] & 0x1F if len(c) > 11 else 0
        if vlr_enable == 0x01:
            vane_h = 'auto'
        else:
            names = ['left','left_mid','center','right_mid','right','wide','spot']
            vane_h = names[vlr_pos] if vlr_pos < len(names) else 'center'
    else:
        vane_h = 'auto'

    auto_3d = bool((c[12] & 0x0C) == 0x04) if len(c) > 12 else False
    error   = c[6] & 0x7F if len(c) > 6 else 0
    if len(c) > 6 and c[6] & 0x80:
        error_code = f'M{error:02d}'
    else:
        error_code = '00' if error == 0 else f'E{error}'
    model   = c[0] & 0x7F if c else 0
    vacant  = bool(c[10] & 0x01) if len(c) > 10 else False

    indoor, outdoor, power_w = _parse_value_segment(value_seg)

    # 3D auto ("Entrust" in the reference library): bits 2-3 of byte 12 read 01.
    # Units on the legacy bus report byte 12 as a constant 1, i.e. always off.
    result = {
        'power':               running,
        'mode':                mode,
        'fan':                 fan,
        'target_temperature':  preset,
        'vane_vertical':       vane_v,
        'vane_horizontal':     vane_h,
        'auto_3d':             auto_3d,
        'error_code':          error_code,
        'model_nr':            model,
        'vacant':              vacant,
        'current_temperature': indoor,
        'outdoor_temperature': outdoor,
        # Energy of the current run in 0.25 kWh steps; the unit resets it at
        # power-on. On a multi-split every running indoor unit reports the
        # whole outdoor unit.
        'energy_run_kwh':      power_w,
        '_byte12':             c[12] if len(c) > 12 else None,
    }
    _LOG.debug(
        'airconStat decoded: power=%s mode=%s fan=%s target=%.1f '
        'indoor=%s outdoor=%s vane_ud=%s vane_lr=%s error=%s',
        result['power'], result['mode'], result['fan'], result['target_temperature'],
        result['current_temperature'], result['outdoor_temperature'],
        result['vane_vertical'], result['vane_horizontal'], result['error_code'],
    )
    return result


def _parse_value_segment(vals: list[int]) -> tuple[float | None, float | None, float | None]:
    """Indoor / outdoor temperature and electric value from the tagged 4-byte blocks."""
    indoor = outdoor = electric = None
    for i in range(0, len(vals) - 3, 4):
        tag, marker, b2, b3 = vals[i], vals[i + 1], vals[i + 2] & 0xFF, vals[i + 3] & 0xFF
        if tag == 0x80 and marker == 0x10:
            outdoor = _OUTDOOR_TEMP[b2]
        elif tag == 0x80 and marker == 0x20:
            indoor = _INDOOR_TEMP[b2]
        elif tag == 0x94 and marker == 0x10:
            electric = round(((b3 << 8) + b2) * 0.25, 2)
    return indoor, outdoor, electric


def normalize_status(raw: dict[str, Any]) -> dict[str, Any]:
    """Decoded unit state of a getAirconStat answer ({} without a state blob)."""
    contents     = raw.get('contents', raw)
    aircon_stat  = contents.get('airconStat')
    if not aircon_stat:
        return {}
    return _parse_aircon_stat(aircon_stat)


def extract_info(raw: dict[str, Any]) -> dict[str, Any]:
    """Module-level fields of a getAirconStat answer (diagnostics, not unit state)."""
    contents = raw.get('contents', raw)
    fw = extract_firmware(raw)
    return {
        'aircon_id': contents.get('airconId', ''),
        'firm_type': fw['firm_type'],
        'wireless': fw['wireless'],
        'mcu': fw['mcu'],
        'led': bool(contents.get('ledStat', 0)),
        'auto_heating': bool(contents.get('autoHeating', 0)),
        'timezone': contents.get('timezone'),
        'remote_list': contents.get('remoteList') or [],
        'num_accounts': contents.get('numOfAccount', 0),
        'updated_by': contents.get('updatedBy'),
    }


def _hex(data: Any) -> str:
    return ' '.join(f'{b:02X}' for b in data)


def debug_blob(aircon_stat_b64: str) -> dict[str, Any]:
    """Byte-level view of a state blob for the raw debug topic."""
    try:
        arr = list(base64.b64decode(aircon_stat_b64))
    except Exception as exc:  # noqa: BLE001 - debug output only
        return {'error': f'undecodable: {exc}'}
    out: dict[str, Any] = {'length': len(arr), 'hex': _hex(arr)}
    if len(arr) >= 22:
        start = arr[18] * 4 + 21
        out['block_offset'] = start
        out['block'] = _hex(arr[start:start + 18])
        seg = arr[start + 19:len(arr) - 2] if start + 19 < len(arr) - 2 else []
        out['segments'] = [_hex(seg[i:i + 4]) for i in range(0, len(seg), 4)]
    return out


def debug_command(aircon_stat_b64: str) -> dict[str, str]:
    """Command and receive halves of a setAirconStat blob (25 bytes each)."""
    raw = base64.b64decode(aircon_stat_b64)
    return {'command': _hex(raw[:25]), 'receive': _hex(raw[25:])}


# ── Encode ────────────────────────────────────────────────────────────────────

def build_update(changes: dict[str, Any]) -> dict[str, Any]:
    """Build airconStatCmd / airconStatRecv blobs from a partial changes dict.

    Encoding follows jeatheak/Mitsubishi-WF-RAC-Integration rac_parser.py exactly:
      command byte[2]:
        OFF  → 0x02
        ON   → 0x03
        mode → 0x20/0x28/0x30/0x2C/0x24 ORed in
        vaneUD msb → 0x40/0x80/0xC0 ORed in
      receive byte[2]:
        ON   → 0x01
        mode → 0x00/0x08/0x10/0x0C/0x04 ORed in (but NOT 0 for auto, so auto adds nothing)
        vaneUD msb → 0x40 for auto

    IMPORTANT: the caller (bridge.apply_changes) MUST add 'airconId' to the
    returned dict before passing to WFRACClient.set_status().

    Accepted keys: power, mode, target_temperature, fan,
                   vane_vertical, vane_horizontal, auto_3d
    """
    _LOG.debug('build_update input: %s', changes)

    stat   = bytearray([0, 0, 0, 0, 0, 255, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
    stat_r = bytearray([0, 0, 0, 0, 0, 255, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])

    # ── Power ──────────────────────────────────────────────────────────
    power = changes.get('power')
    if power is not None:
        if isinstance(power, str):
            running = power.strip().lower() in {'true', '1', 'on', 'yes'}
        else:
            running = bool(power)
    else:
        running = False
    _LOG.debug('build_update: power=%s → running=%s', power, running)

    if running:
        stat[2]   |= 0x03
        stat_r[2] |= 0x01
    else:
        stat[2]   |= 0x02
        # stat_r[2] stays 0x00 for off (no bit set)

    # ── Mode ───────────────────────────────────────────────────────────
    mode = str(changes.get('mode', 'auto')).strip().lower()
    # command blob uses +0x20 offset; receive blob uses raw map
    _CMD_MODE = {'auto': 0x20, 'cool': 0x28, 'heat': 0x30, 'fan_only': 0x2C, 'fan': 0x2C, 'dry': 0x24}
    _RCV_MODE = {'auto': 0x00, 'cool': 0x08, 'heat': 0x10, 'fan_only': 0x0C, 'fan': 0x0C, 'dry': 0x04}
    stat[2]   |= _CMD_MODE.get(mode, 0x20)
    stat_r[2] |= _RCV_MODE.get(mode, 0x00)
    _LOG.debug('build_update: mode=%s → cmd=0x%02X rcv=0x%02X',
              mode, _CMD_MODE.get(mode, 0x20), _RCV_MODE.get(mode, 0x00))

    # ── Fan ────────────────────────────────────────────────────────────
    fan = str(changes.get('fan', 'auto')).strip().lower()
    _CMD_FAN = {'auto': 0x0F, 'quiet': 0x08, 'low': 0x09, 'medium': 0x0A, 'high': 0x0E}
    _RCV_FAN = {'auto': 0x07, 'quiet': 0x00, 'low': 0x01, 'medium': 0x02, 'high': 0x06}
    stat[3]   |= _CMD_FAN.get(fan, 0x0F)
    stat_r[3] |= _RCV_FAN.get(fan, 0x07)

    # ── Vane up/down ──────────────────────────────────────────────────
    vane_ud = str(changes.get('vane_vertical', 'auto')).strip().lower()
    # command blob
    _CMD_UD = {
        'auto':     (0xC0, 0x80), 'high':     (0x80, 0x80), 'up_mid':   (0x80, 0x90),
        'middle':   (0x80, 0xA0), 'down_mid': (0x80, 0xB0),
    }
    uc, ud = _CMD_UD.get(vane_ud, (0xC0, 0x80))
    stat[2] |= uc
    stat[3] |= ud
    # receive blob
    if vane_ud == 'auto':   stat_r[2] |= 0x40
    elif vane_ud == 'up_mid': stat_r[3] |= 0x10
    elif vane_ud == 'middle': stat_r[3] |= 0x20
    elif vane_ud == 'down_mid': stat_r[3] |= 0x30
    # high → 0 (nothing extra)

    # ── Vane left/right ───────────────────────────────────────────────
    vane_lr = str(changes.get('vane_horizontal', 'auto')).strip().lower()
    _CMD_LR = {
        'auto':      (0x03, 0x10), 'left':     (0x02, 0x10), 'left_mid':  (0x02, 0x11),
        'center':    (0x02, 0x12), 'right_mid':(0x02, 0x13), 'right':     (0x02, 0x14),
        'wide':      (0x02, 0x15), 'spot':     (0x02, 0x16),
    }
    lc, lp = _CMD_LR.get(vane_lr, (0x03, 0x10))
    stat[12] |= lc
    stat[11] |= lp
    if vane_lr == 'auto':
        stat_r[12] |= 0x01
    else:
        names = ['left', 'left_mid', 'center', 'right_mid', 'right', 'wide', 'spot']
        stat_r[11] |= names.index(vane_lr) if vane_lr in names else 0

    # ── Temperature ───────────────────────────────────────────────────
    temp = changes.get('target_temperature')
    if temp is not None:
        t = _setpoint(temp)
        if mode in ('fan_only', 'fan'):
            t = 25.0
        stat[4]   |= int(t / 0.5) + 128
        stat_r[4] |= int(t / 0.5)
        _LOG.debug('build_update: target_temperature=%.1f → stat[4]=0x%02X stat_r[4]=0x%02X',
                  t, stat[4], stat_r[4])

    # ── 3D Auto ───────────────────────────────────────────────────────
    # Command byte 12: 0x0C = on, 0x08 = off (0x08 marks the field as set).
    # Receive byte 12: 0x04 = on.
    auto_3d = changes.get('auto_3d')
    if auto_3d is not None:
        auto_3d_on = str(auto_3d).strip().lower() in {'true', '1', 'on', 'yes'} if isinstance(auto_3d, str) else bool(auto_3d)
    else:
        auto_3d_on = False
    stat[12] |= 0x0C if auto_3d_on else 0x08
    if auto_3d_on:
        stat_r[12] |= 0x04

    # ── CRC + pack ────────────────────────────────────────────────────
    def with_crc(b: bytearray) -> bytearray:
        b = b + bytearray([1, 255, 255, 255, 255])
        crc = _crc16_ccitt(list(b))
        return b + bytearray([crc & 0xFF, (crc >> 8) & 0xFF])

    cmd_bytes = with_crc(stat)
    rcv_bytes = with_crc(stat_r)
    _LOG.debug('build_update cmd: %s', ' '.join(f'{b:02X}' for b in cmd_bytes))
    _LOG.debug('build_update rcv: %s', ' '.join(f'{b:02X}' for b in rcv_bytes))

    combined = cmd_bytes + rcv_bytes
    aircon_stat_b64 = base64.b64encode(bytes(combined)).decode()
    _LOG.debug('build_update airconStat=%s…', aircon_stat_b64[:20])

    # NOTE: airconId is intentionally NOT included here.
    # bridge.apply_changes() adds it: payload['airconId'] = runtime.config.device_id
    return {'airconStat': aircon_stat_b64}


def _setpoint(value: Any) -> float:
    """Round to the nearest 0.5 °C and clamp to SETPOINT_MIN..SETPOINT_MAX."""
    t = round(float(value) * 2) / 2
    clamped = min(max(t, SETPOINT_MIN), SETPOINT_MAX)
    if clamped != t:
        _LOG.warning('Setpoint %.1f out of range, using %.1f', t, clamped)
    return clamped
