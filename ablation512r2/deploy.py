#!/usr/bin/env python3
"""Commit-pinned transfer of the frozen ablation fixture and independent runner."""
import argparse
import base64
import hashlib
import json
import os
import pathlib
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    config=json.loads(pathlib.Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert config['port']==31537
    p=pathlib.Path(__file__).resolve().parent
    files={f.relative_to(p/'assets').as_posix():f for f in (p/'assets').rglob('*') if f.is_file()}
    files.update({n:p/n for n in ('host.cpp','clock.cpp','runner.py','remote.py','gate.py','README.md')})
    assets={}
    for name,f in files.items():
        data=f.read_bytes();assets[name]=dict(sha256=hashlib.sha256(data).hexdigest(),data=base64.b64encode(data).decode())
    home=pathlib.Path.home();key=None
    for here,dirs,names in os.walk(home):
        if len(pathlib.Path(here).relative_to(home).parts)>=5:dirs[:]=[]
        if 'public_huabei3_fp8.pem' in names:key=str(pathlib.Path(here)/'public_huabei3_fp8.pem');break
    assert key,'Authorized SSH key not found'
    remote=(p/'remote.py').read_text(encoding='utf-8')
    body="set -euo pipefail\npython3 -B - <<'ABLATION_TASK'\n"+remote+'\ntask_config='+repr(config)+'\ntry:\n    main(task_config,'+repr(assets)+')\nexcept Exception:\n    failure(task_config)\n    sys.exit(1)\nABLATION_TASK\n'
    argv=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-i',key,'-p','31537',
        'ma-user@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','bash -s']
    r=subprocess.run(argv,input=body.encode(),capture_output=True,timeout=1100)
    print(json.dumps(dict(phase=config['phase'],ssh_rc=r.returncode,output=r.stdout.decode(errors='backslashreplace'),
        bounded_stderr=r.stderr.decode(errors='backslashreplace')[:1200]),ensure_ascii=True))
    return int(r.returncode!=0)


if __name__=='__main__':sys.exit(main())
