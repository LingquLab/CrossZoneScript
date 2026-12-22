import contextlib
import datetime
import json
import shlex
import subprocess

import peer_two_each32_remaining
from peer_two_each32_run import STAGE

REVISION = '064771120f65ab1a424faf9989f6d60c42d0b64e'


def main():
    state = json.loads((STAGE/'peer-two-deploy-state.json').read_text())
    assert state['revision'] == REVISION
    remote = state['remote']
    stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
    log = STAGE/('peer-two-each32-resume-'+stamp+'.log')
    # 仅续跑已有独立目录的未通过档位，不重新部署或覆盖任何成功记录。
    with log.open('w', encoding='utf-8') as stream, contextlib.redirect_stdout(stream):
        peer_two_each32_remaining.main()
    query = ("import pathlib,json; root=pathlib.Path("+repr(remote+'/two-jetty-each32-matrix')+"); "
             "values=[json.loads(p.read_text()) for p in root.glob('*/*/*/result.json')]; "
             "assert len(values)==2; "
             "assert {(v['path'],v['tokens_per_wqe'],v['tokens_per_peer']) for v in values}=={(p,g,t) for p in ['within_4p','same_zone_across_4p'] for g in [16] for t in [64]}; "
             "assert all(v['revision']=='"+REVISION+"' and v['payload_verified'] and v['worker_exit_checked'] and v['jettys_created_per_rank']==6 and v['jettys_active_per_rank']==6 and v['forwarders_per_rank']==6 and v['cores_per_target']==2 and v['tokens_per_jetty']==32 and v['wqes_per_jetty']==2 and v['wqe_token_histogram_per_rank']=={'16':12} for v in values); "
             "fields=['path','tokens_per_peer','tokens_per_jetty','wqes_per_jetty','tokens_per_wqe','token_bytes','warmup','measured','total_send_bytes','system_send_GBps','system_duration_us','wqes_per_rank','wqe_token_histogram_per_rank','payload_verified','worker_exit_checked','jettys_created_per_rank','forwarders_per_rank','cores_per_target']; "
             "print(json.dumps({'all_2_cases_passed':True,'revision':'"+REVISION+"','matrix':str(root),'cases':[{k:v[k] for k in fields} for v in values]}))")
    result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                             'root@90.90.93.79', 'python3 -c '+shlex.quote(query)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr[-1600:]
    assert len(result.stdout.encode()) < 16000
    print(result.stdout, end='')


if __name__ == '__main__':
    main()
