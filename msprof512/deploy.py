#!/usr/bin/env python3
"""Run bounded independent P0 discovery on both authorized protected hosts."""
import argparse
import concurrent.futures
import json
import os
import pathlib
import subprocess
import sys

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    config=json.loads(pathlib.Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    phase=config['phase'];assert phase in ('P0','P1_pilot','P1','P1_inspect','P1_hardware_inspect','P1_attribution','P1_recovery')
    ports=config.get('ports',[31537,30162]) if phase=='P0' else [31537]
    if phase=='P0':assert sorted(ports)==[30162,31537]
    else:assert config.get('port',31537)==31537
    home=pathlib.Path.home();key=None
    for here,dirs,files in os.walk(home):
        if len(pathlib.Path(here).relative_to(home).parts)>=5:dirs[:]=[]
        if 'public_huabei3_fp8.pem' in files:key=str(pathlib.Path(here)/'public_huabei3_fp8.pem');break
    assert key,'Authorized SSH key unavailable'
    p=pathlib.Path(__file__).resolve().parent
    remote=(p/('remote_p0.py' if phase=='P0' else 'remote_p1.py')).read_text(encoding='utf-8')
    gate=(p.parent/'finalwait/gate.py').read_text(encoding='utf-8')
    def one(port):
        task=dict(config,port=port)
        body="set -euo pipefail\npython3 - <<'MSPROF_TASK'\n"+remote+'\nmain('+repr(task)+','+repr(gate)+')\nMSPROF_TASK\n'
        argv=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-i',key,'-p',str(port),
            'ma-user@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','bash -s']
        try:
            r=subprocess.run(argv,input=body.encode('utf-8'),capture_output=True,timeout=240 if phase=='P0' else 1100)
            return dict(port=port,ssh_rc=r.returncode,output=r.stdout.decode(errors='backslashreplace'),
                bounded_stderr=r.stderr.decode(errors='backslashreplace')[:1000])
        except subprocess.TimeoutExpired:
            return dict(port=port,ssh_rc=124,output='',bounded_stderr='Read-only P0 SSH timeout')
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        rows=list(pool.map(one,ports))
    print(json.dumps(dict(phase=phase,hosts=rows),ensure_ascii=True))
    return 0 if all(r['ssh_rc']==0 for r in rows) else 1

if __name__=='__main__':sys.exit(main())
