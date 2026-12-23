#!/usr/bin/env python3
"""Commit-pinned bridge entry; transfer only the authorized test assets."""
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
    files = {n: p / n for n in ('host.cpp','clock.cpp','runner.py','remote.py','gate.py','support.py','README.md')}
    for f in (p / 'probe').iterdir():
        if f.is_file(): files['issue32/' + f.name] = f
    for f in (p / 'model_stubs').iterdir():
        if f.is_file(): files['model_stubs/' + f.name] = f
    rr = p.parent / 'rr32'
    for n in ('contract.h','kernel.cpp','round_robin.h','validate.h'):
        files['rr32/' + n] = rr / n
    for f in (rr / 'include').rglob('*'):
        if f.is_file(): files[f.relative_to(rr).as_posix()] = f
    assets = {}
    for n, f in files.items():
        data = f.read_bytes()
        assets[n] = dict(sha256=hashlib.sha256(data).hexdigest(),data=base64.b64encode(data).decode())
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
    body = ("set -euo pipefail\npython3 - <<'ISSUE32_REMOTE'\n" + remote +
            '\ntry:\n    main(' + repr(args) + ', ' + repr(assets) +
            ')\nexcept Exception as e:\n    print(json.dumps({"state":"STOP_FAILURE","error":type(e).__name__+": "+str(e)},ensure_ascii=True),flush=True)\n    sys.exit(1)\nISSUE32_REMOTE\n')
    cmd = ['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-i',key,'-p',str(args['port']),
           'ma-user@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','bash -s']
    r = subprocess.run(cmd,input=body.encode('utf-8'),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                       timeout=550 if args['phase']=='prepare' else 1250)
    print(json.dumps(dict(ssh_rc=r.returncode,phase=args['phase'],
          output=r.stdout.decode('utf-8',errors='backslashreplace'),
          bounded_stderr=r.stderr.decode('utf-8',errors='backslashreplace')[:1500]),ensure_ascii=True))
    return 0 if r.returncode==0 else 1

if __name__=='__main__':
    sys.exit(main())
