"""Per-split/seed graph kernel-only benchmark. Stop on first failed gate."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from health import check_cards_idle

cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root'])
run=root/('clock-bench-'+str(time.time_ns()));run.mkdir()
report={'root':str(root),'run':str(run),'host':cfg['host'],'revision':cfg['revision'],'cann':cfg['cann'],'results':{}}
try:
    raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
    env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
    env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
    env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
    for key in ['EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME']:env[key]=str(root/'jit-cache')
    for cores,batches in [(24,[32,64,128]),(28,[64,128])]:
        for seed in (1,2,3):
            pre=check_cards_idle();assert pre['idle16'],'Device admission failed'
            label=f'c{cores}_seed{seed}'
            output=run/(label+'.json')
            cmd=[str(root/'runtime/bin/python'),str(root/'scripts/npu_bench.py'),'--seed',str(seed),'--batches',*[str(b) for b in batches],'--st-path',str(root/'source/tests/elastic/test_ep_low_latency.py'),'--work-dir',str(run/label),'--out',str(output),'--master-port','29851','--shmem-endpoint','tcp://127.0.0.1:29852']
            env['DEEPEP_UBX_EP16_DIRECT_SEND_CORES']=str(cores)
            with (run/(label+'.log')).open('w') as log:
                p=subprocess.Popen(cmd,cwd=str(root),env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
                (run/'active.json').write_text(json.dumps({'label':label,'pgid':p.pid}))
                try:rc=p.wait(timeout=600)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid,signal.SIGTERM)
                    try:p.wait(timeout=8)
                    except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
                    raise RuntimeError('Owned benchmark group timed out')
            assert rc==0,'Benchmark failed; inspect '+label+'.log'
            d=json.loads(output.read_text());assert set(d)=={'v1_bs'+str(b) for b in batches}
            report['results'][label]={key:{k:v for k,v in value.items() if k!='rank_samples'} for key,value in d.items()}
            (run/'receipt.json').write_text(json.dumps(report,indent=2))
    report['status']='PASS'
except Exception as exc:report.update(status='FAIL',error=str(exc)[-300:])
report['post']=check_cards_idle()
if not report['post']['idle16']:report['status']='FAIL'
(run/'receipt.json').write_text(json.dumps(report,indent=2))
# Keep all raw50samples/rank local; export main outcome only.
compact={k:v for k,v in report.items() if k!='results'}
compact['columns']=['slow_mean','slow_p99','tail10_slow_mean']
compact['results']={k:{case:[v[x] for x in compact['columns']] for case,v in cases.items()} for k,cases in report['results'].items()}
s=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<3100;print(s)
sys.exit(0 if report['status']=='PASS' else 1)
