#!/usr/bin/env python3
"""Bridge 入口：从固定 Git 快照传送原始字节，执行已授权的单个远端阶段。"""
import argparse
import base64
import hashlib
import json
import os
import pathlib
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['port'] == 31537
    p = pathlib.Path(__file__).resolve().parent
    assets = {}
    for f in p.rglob('*'):
        if f.is_file() and f.name not in ('deploy.py', '.gitattributes') and '__pycache__' not in f.parts:
            data = f.read_bytes()
            assets[f.relative_to(p).as_posix()] = dict(sha256=hashlib.sha256(data).hexdigest(),
                                                      data=base64.b64encode(data).decode())
    key = None
    home = pathlib.Path.home()
    for here, dirs, files in os.walk(home):
        if len(pathlib.Path(here).relative_to(home).parts) >= 5:
            dirs[:] = []
        if 'public_huabei3_fp8.pem' in files:
            key = str(pathlib.Path(here) / 'public_huabei3_fp8.pem')
            break
    assert key, 'KEY_NOT_FOUND'
    remote = (p / 'remote.py').read_text(encoding='utf-8')
    body = ('set -euo pipefail\npython3 - <<\'RR32_REMOTE\'\n' + remote +
            '\ntry:\n    main(' + repr(args) + ', ' + repr(assets) +
            ')\nexcept Exception as e:\n    print(json.dumps({"state":"STOP_FAILURE","error":type(e).__name__+": "+str(e)},ensure_ascii=True),flush=True)\n    sys.exit(1)\nRR32_REMOTE\n')
    cmd = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-i', key, '-p', str(args['port']),
           'ma-user@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com', 'bash -s']
    r = subprocess.run(cmd, input=body.encode('utf-8'), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=520 if args['phase'] in ('prepare', 'build') else 1250)
    out = r.stdout.decode('utf-8', errors='backslashreplace')
    error = r.stderr.decode('utf-8', errors='backslashreplace')
    print(json.dumps({'ssh_rc': r.returncode, 'phase': args['phase'], 'output': out,
                      'bounded_stderr': error[:2000]}, ensure_ascii=True))
    return 0 if r.returncode == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
