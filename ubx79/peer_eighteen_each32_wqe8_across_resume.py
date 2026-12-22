import contextlib
import datetime
import json
import shlex
import subprocess

import peer_eighteen_each32_wqe8_across_remaining
from peer_eighteen_each32_wqe8_across_run import STAGE

REVISION = '4f90674f6202d1b1381bbba3c106c8ec950cc588'


def main():
    state = json.loads((STAGE/'peer-eighteen-deploy-state.json').read_text())
    assert state['revision'] == REVISION
    remote = state['remote']
    stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
    log = STAGE/('peer-eighteen-each32-wqe8-across-resume-'+stamp+'.log')
    # 仅续跑已有独立目录的未通过档位，不重新部署或覆盖任何成功记录。
    with log.open('w', encoding='utf-8') as stream, contextlib.redirect_stdout(stream):
        peer_eighteen_each32_wqe8_across_remaining.main()
    query = ("import pathlib,json; root=pathlib.Path("+repr(remote+'/eighteen-jetty-each32-wqe8-across-matrix')+"); "
             "values=[json.loads(p.read_text()) for p in root.glob('*/*/*/result.json')]; "
             "assert len(values)==1; "
             "assert {(v['path'],v['tokens_per_wqe'],v['tokens_per_peer']) for v in values}=={(p,g,t) for p in ['same_zone_across_4p'] for g in [8] for t in [576]}; "
             "assert all(v['revision']=='"+REVISION+"' and v['metric']=='doorbell_to_tail_cqe_poll' and v['payload_verified'] and v['worker_exit_checked'] and v['jettys_created_per_rank']==54 and v['jettys_active_per_rank']==54 and v['forwarders_per_rank']==54 and v['cores_per_target']==18 and v['tokens_per_jetty']==32 and v['wqes_per_jetty']==4 and v['wqe_token_histogram_per_rank']=={'8':216} for v in values); "
             "fields=['metric','rank_window','system_window','per_rank','rank_mean_average_GBps','path','tokens_per_peer','tokens_per_jetty','wqes_per_jetty','tokens_per_wqe','token_bytes','warmup','measured','total_send_bytes','system_send_GBps','system_duration_us','wqes_per_rank','wqe_token_histogram_per_rank','payload_verified','worker_exit_checked','jettys_created_per_rank','forwarders_per_rank','cores_per_target']; "
             "print(json.dumps({'requested_case_passed':True,'revision':'"+REVISION+"','matrix':str(root),'cases':[{k:v[k] for k in fields} for v in values]}))")
    result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                             'root@90.90.93.79', 'python3 -c '+shlex.quote(query)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr[-1600:]
    assert len(result.stdout.encode()) < 16000
    print(result.stdout, end='')


if __name__ == '__main__':
    main()
