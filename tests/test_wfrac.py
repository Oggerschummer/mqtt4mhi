"""Protocol codec and client: decoding, encoding, account management."""
import base64

import pytest

from conftest import state_blob
from mqtt4mhi import wfrac as W


def decode(**kw):
    return W._parse_aircon_stat(state_blob(**kw))


def halves(b64):
    raw = base64.b64decode(b64)
    return raw[:25], raw[25:]


# ── decoding ────────────────────────────────────────────────────────────────

def test_cold_temperatures_decode_without_error():
    # raw bytes < 128 crashed 1.0.0 (outdoor < 9.7 °C, indoor < 17.2 °C)
    st = decode(segments=[0x80, 0x10, 0x40, 0x00, 0x80, 0x20, 0x70, 0x00])
    assert st['outdoor_temperature'] == W._OUTDOOR_TEMP[0x40] == -8.0
    assert st['current_temperature'] == W._INDOOR_TEMP[0x70] == 13.0


def test_value_segment_is_parsed_by_tag_in_any_order():
    st = decode(segments=[0x94, 0x10, 0x10, 0x01, 0x80, 0x20, 0x9A, 0x00, 0x80, 0x10, 0x90, 0x00])
    assert st['energy_run_kwh'] == ((0x01 << 8) + 0x10) * 0.25
    assert st['current_temperature'] == W._INDOOR_TEMP[0x9A]
    assert st['outdoor_temperature'] == W._OUTDOOR_TEMP[0x90]


@pytest.mark.parametrize('segments', [[0x80, 0x20, 0x9A, 0x00], [0x80, 0x20], []])
def test_missing_or_truncated_segments(segments):
    st = decode(segments=segments)
    assert st['outdoor_temperature'] is None


def test_vertical_vane_positions():
    assert decode(c2=0x89, c3=0x37)['vane_vertical'] == 'down_mid'
    assert decode(c2=0x89, c3=0x17)['vane_vertical'] == 'up_mid'
    assert decode(c2=0x49, c3=0x17)['vane_vertical'] == 'auto'
    assert decode(c2=0x89, c3=0xC7)['vane_vertical'] == 'auto'  # undefined position


def test_error_codes():
    assert decode(c6=0)['error_code'] == '00'
    assert decode(c6=0x05)['error_code'] == 'E5'
    assert decode(c6=0x85)['error_code'] == 'M05'


def test_auto_3d_read():
    assert decode(c12=0x05)['auto_3d'] is True
    assert decode(c12=0x01)['auto_3d'] is False  # legacy bus constant


def test_null_firmware_sections():
    raw = {'contents': {'airconStat': state_blob(), 'wireless': None, 'mcu': None}}
    assert W.extract_info(raw)['mcu'] == ''
    assert W.normalize_status(raw)['power'] is True


def test_debug_blob_splits_block_and_segments():
    out = W.debug_blob(state_blob())
    assert len(out['block'].split()) == 18
    assert out['segments'][0] == '80 20 9A 00'


# ── encoding ────────────────────────────────────────────────────────────────

def test_auto_3d_encoding():
    cmd, rcv = halves(W.build_update({'power': True, 'auto_3d': True})['airconStat'])
    assert cmd[12] & 0x0C == 0x0C and rcv[12] & 0x04
    cmd, rcv = halves(W.build_update({'power': True, 'auto_3d': False})['airconStat'])
    assert cmd[12] & 0x0C == 0x08 and not rcv[12] & 0x04


@pytest.mark.parametrize('value,expected', [(22.7, 22.5), (22.8, 23.0), (35, 30.0), (10, 18.0), ('21.5', 21.5)])
def test_setpoint_rounded_and_clamped(value, expected):
    cmd, rcv = halves(W.build_update({'power': True, 'mode': 'cool', 'target_temperature': value})['airconStat'])
    assert rcv[4] == int(expected * 2) and cmd[4] == int(expected * 2) + 128


def test_crc_appended():
    cmd, _ = halves(W.build_update({'power': True})['airconStat'])
    crc = W._crc16_ccitt(list(cmd[:23]))
    assert cmd[23] == crc & 0xFF and cmd[24] == crc >> 8


# ── account management ──────────────────────────────────────────────────────

@pytest.mark.parametrize('model,fw,expected', [
    (0, {'mcu': '131', 'wireless': '010'}, 'v1'),
    (0, {'mcu': '142', 'wireless': '010'}, 'v2'),
    (0, {'mcu': '222', 'wireless': '033'}, 'v2'),
    (0, {'mcu': '200', 'wireless': '025'}, 'v1'),
    (3, {'mcu': '131', 'wireless': '040'}, 'v2'),
    (3, {'mcu': '142', 'wireless': '039'}, 'v1'),
    (0, {'mcu': '', 'wireless': ''}, 'v1'),
])
def test_account_mode_rule(model, fw, expected):
    assert W.account_mode_for(model, fw) == expected


def test_v2_envelope_only_for_write_commands(unit):
    unit.mcu = '142'
    client = W.WFRACClient('10.0.0.5', 51443, 'dev', 'own-uuid', 5, account_mode='v2', mac='AABBCCFFFFFF')
    client.get_status()
    client.set_status({'airconId': 'AABBCCFFFFFF', 'airconStat': W.build_update({'power': True})['airconStat']})
    read, write = unit.log[0], unit.log[1]
    assert (read['apiVer'], read['operatorId']) == ('1.0', 'own-uuid')
    assert (write['apiVer'], write['operatorId'], write['opemode']) == ('2.0', 'AABBCCFFFFFF', 0)


def test_registration_falls_back_to_other_format(unit):
    unit.mcu = '142'  # unit wants V2, client starts in V1
    client = W.WFRACClient('10.0.0.5', 51443, 'dev', 'own-uuid', 5, mac='AABBCCFFFFFF')
    code, mode, fallback = client.register('AABBCCFFFFFF')
    assert (code, mode, fallback) == (0, 'v2', True)
    assert 'AABBCCFFFFFF' in unit.accounts


def test_requests_are_serialised_and_sessions_closed(unit, monkeypatch):
    import threading
    import time
    import requests
    active, overlap, opened, closed = [0], [0], [0], [0]
    lock = threading.Lock()
    orig_post, orig_close, orig_init = requests.Session.post, requests.Session.close, requests.Session.__init__

    def slow_post(self, url, json=None, **kw):
        with lock:
            active[0] += 1
            overlap[0] += active[0] > 1
        time.sleep(0.005)
        with lock:
            active[0] -= 1
        return orig_post(self, url, json=json, **kw)

    def counting_init(self, *a, **k):
        opened[0] += 1
        orig_init(self, *a, **k)

    def counting_close(self):
        closed[0] += 1
        orig_close(self)

    monkeypatch.setattr(requests.Session, 'post', slow_post)
    monkeypatch.setattr(requests.Session, '__init__', counting_init)
    monkeypatch.setattr(requests.Session, 'close', counting_close)
    client = W.WFRACClient('10.0.0.5', 51443, 'dev', 'own-uuid', 5)
    threads = [threading.Thread(target=client.get_status) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert overlap[0] == 0
    assert opened[0] == closed[0] == 8
