"""Bounded first-kernel check; stops and retains the first actual failure."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from health import check_cards_idle

config=json.loads(Path(sys.argv[1]).read_text());root=Path(config['root'])
phase=sys.argv[2] if len(sys.argv)>2 else 'smoke'
report={'phase':phase,'host':config['host'],'revision':config['revision'],'root':str(root)}
run=root/(phase+'-'+str(time.time_ns()));run.mkdir()
receipt=run/'receipt.json'
try:
    pre=check_cards_idle();report['pre']=pre
    assert pre['idle16'],'Device admission failed; no launch'
    raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+config['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
    env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
    env.update(SHMEM_ROOT=config['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
    env['LD_LIBRARY_PATH']=config['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
    for key in ['EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME']:env[key]=str(root/'jit-cache')
    output=run/'results.json'
    cmd=[str(root/'runtime/bin/python'),str(root/'scripts/npu_smoke.py'),'--phase',phase,'--out',str(output)]
    with (run/'device.log').open('w') as log:
        p=subprocess.Popen(cmd,cwd=str(root),env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        report.update(status='RUNNING',owned_pgid=p.pid,device_launch=True);receipt.write_text(json.dumps(report,indent=2))
        try:rc=p.wait(timeout=180 if phase=='smoke' else 600)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGTERM)
            try:p.wait(timeout=8)
            except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
            raise RuntimeError('Owned group timed out; preserve evidence, do not replay')
    report['device_exit_code']=rc
    if rc:
        lines=(run/'device.log').read_text(errors='replace').splitlines()
        hits=[line[:240] for line in lines if re.search('error:|AssertionError|RuntimeError|ValueError|Exception|Compile failed',line,re.I)]
        report['first_errors']=hits[:6]
    assert rc==0,'Direct device check failed; inspect first errors'
    data=json.loads(output.read_text());assert data['pass'] and data['ranks']==16
    report.update(status='PASS',case_count=len(data['cases']),cases=data['cases'])
except Exception as exc:report.update(status='FAIL',error=str(exc)[-300:])
receipt.write_text(json.dumps(report,indent=2))
try:report['post']=check_cards_idle()
except Exception as exc:report['post']={'idle16':False,'error':type(exc).__name__}
if not report['post']['idle16']:report['status']='FAIL'
receipt.write_text(json.dumps(report,indent=2))
text=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3000
print(text)
sys.exit(0 if report['status']=='PASS' else 1)
