#!/usr/bin/env python3
"""Generate codec test vectors from the mqtt4mhi Python implementation.

The Java codec must produce exactly the same results (differential test).
Usage (from the repository root): python3 tools/gen_vectors.py [OUTPUT]
OUTPUT defaults to the binding checkout next to this one:
../openhab-binding-mhi-wfrac/src/test/resources/vectors.json
"""
import base64
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mqtt4mhi import wfrac  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / 'openhab-binding-mhi-wfrac/src/test/resources/vectors.json'
rnd = random.Random(4711)


def blob(header_words: int) -> str:
    header = [rnd.randrange(256) for _ in range(21 + header_words * 4)]
    header[18] = header_words
    block = [rnd.randrange(256) for _ in range(18)]
    segs = []
    for _ in range(rnd.randrange(0, 6)):
        kind = rnd.randrange(5)
        if kind == 0:
            segs += [0x80, 0x20, rnd.randrange(256), rnd.randrange(256)]
        elif kind == 1:
            segs += [0x80, 0x10, rnd.randrange(256), rnd.randrange(256)]
        elif kind == 2:
            segs += [0x94, 0x10, rnd.randrange(256), rnd.randrange(256)]
        else:
            segs += [rnd.randrange(256) for _ in range(4)]
    if rnd.random() < 0.2:
        segs += [rnd.randrange(256) for _ in range(rnd.randrange(1, 4))]  # ragged tail
    return base64.b64encode(bytes(header + block + [rnd.randrange(256)] + segs + [0, 0])).decode()


KEYS = ('power', 'mode', 'fan', 'target_temperature', 'vane_vertical', 'vane_horizontal', 'auto_3d',
        'error_code', 'model_nr', 'vacant', 'current_temperature', 'outdoor_temperature', 'energy_run_kwh',
        '_byte12')

decode = []
for i in range(800):
    b = blob(rnd.choice([0, 0, 0, 1, 2]))
    s = wfrac._parse_aircon_stat(b)
    decode.append({'blob': b, 'expected': {k: s.get(k) for k in KEYS}})
# a few malformed / short blobs
for b in ['', 'AAAA', base64.b64encode(bytes(21)).decode(), base64.b64encode(bytes([0] * 18 + [9] + [0] * 10)).decode()]:
    decode.append({'blob': b, 'expected': None if not wfrac.normalize_status({'airconStat': b}) else 'x'})

encode = []
for i in range(800):
    st = {
        'power': rnd.random() < 0.5,
        'mode': rnd.choice(wfrac.MODE_OPTIONS),
        'fan': rnd.choice(wfrac.FAN_OPTIONS),
        'vane_vertical': rnd.choice(wfrac.VANE_VERTICAL_OPTIONS),
        'vane_horizontal': rnd.choice(wfrac.VANE_HORIZONTAL_OPTIONS),
        'target_temperature': rnd.choice([rnd.randrange(30, 70) / 2, rnd.uniform(10, 35), 21.25, 22.75]),
        'auto_3d': rnd.random() < 0.5,
    }
    encode.append({'state': st, 'expected': wfrac.build_update(st)['airconStat']})

setpoint = [{'value': v, 'expected': wfrac._setpoint(v)} for v in
            [17.0, 17.9, 18.0, 18.25, 18.75, 21.25, 21.75, 22.4, 22.6, 30.0, 30.5, 45.0, -3.0]]

crc = []
for i in range(200):
    data = [rnd.randrange(256) for _ in range(rnd.randrange(1, 40))]
    crc.append({'data': data, 'expected': wfrac._crc16_ccitt(data)})

firmware = []
for model in (None, 0, 3, 5):
    for wireless in ('', '010', '025', '033', '039', '040', '054', 'x'):
        for mcu in ('', '131', '139', '140', '142', '199', '200', '219', '220', '222', '299', '300', '999', 'abc'):
            fw = {'firm_type': 'WF-RAC', 'wireless': wireless, 'mcu': mcu}
            firmware.append({'model': model, 'wireless': wireless, 'mcu': mcu,
                             'expected': wfrac.account_mode_for(model, fw)})

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps({'decode': decode, 'encode': encode, 'setpoint': setpoint, 'crc': crc,
                           'firmware': firmware}))
print(f'wrote {OUT} ({len(decode)} decode, {len(encode)} encode, {len(crc)} crc, {len(firmware)} firmware)')
