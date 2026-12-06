#!/usr/bin/env python3
"""Serve the simulated WF-RAC unit of the mqtt4mhi tests over plain HTTP (dev/integration testing).

The binding tries HTTPS first and falls back to HTTP, so it can talk to this server.
Usage (from the repository root):
  python3 openhab-binding-mhi-wfrac/tools/fake_unit_server.py [--port 51443] [--mcu 131] [--wireless 010] [--aws-only] [--bind 127.0.0.2] [--mac AABBCCFFFFFF]
"""
import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import conftest  # noqa: E402
from conftest import FakeUnit  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--bind', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=51443)
    ap.add_argument('--mcu', default='131')
    ap.add_argument('--wireless', default='010')
    ap.add_argument('--aws-only', action='store_true')
    ap.add_argument('--mac', default=conftest.MAC, help='airconId/MAC of the simulated unit')
    args = ap.parse_args()
    conftest.MAC = args.mac
    unit = FakeUnit(mcu=args.mcu, wireless=args.wireless, aws_only=args.aws_only)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
            try:
                answer = unit.handle(body)
            except AssertionError as exc:
                answer = {'result': 98, 'error': str(exc)}
            print('REQ', json.dumps(body), '-> result', answer.get('result'), flush=True)
            data = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    ThreadingHTTPServer((args.bind, args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
