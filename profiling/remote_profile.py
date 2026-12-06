"""Dedicated, bounded profiler run; retains raw synthetic evidence only in new run dir."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from profile_common import ROOT, SRC, PY, check_cards_idle, build_env


def main():
    mask=int(sys.argv[1]);assert mask in (14,15)
    run=ROOT/('stage-profile-mask'+str(mask)+'-'+str(time.time_ns()))
    run.mkdir()
    report=dict(status='STARTING',root=str(ROOT),run=str(run),mask=mask,
                revision='a844da64a751cd64b187e8a1501d74cb9b340427',base='c8fa5f5d914342d745bb21c1f3d4e74139640683')
    state=run/'receipt.json'
    process=None
    try:
        report['pre']=check_cards_idle()
        assert report['pre']['idle16'], 'Devices busy/indeterminate; no launch'
        env=build_env()
        env['DEEPEP_UBX_EP16_COMBINE_OPT_MASK']=str(mask)
        env['DEEPEP_UBX_EP16_COMBINE_META']='1'
        # Build-local runtime and cache; accepted stage2 source/wheel/cache untouched.
        for key in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):
            env[key]=str(ROOT/'jit-cache')
        scripts=ROOT/'profile-scripts'
        cmd=[str(PY),str(scripts/'npu_profile_worker.py'),'--st-path',str(SRC/'tests/elastic/test_ep_low_latency.py'),
             '--work-dir',str(run/'ranks'),'--out',str(run/'summary.json'),
             '--master-port','29741','--shmem-endpoint','tcp://127.0.0.1:29742']
        state.write_text(json.dumps(report,indent=2))
        with (run/'device.log').open('w') as log:
            process=subprocess.Popen(cmd,cwd=str(ROOT),env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            report.update(owned_pgid=process.pid,device_launch=True)
            state.write_text(json.dumps(report,indent=2))
            try:rc=process.wait(timeout=1400)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGTERM)
                try:process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=10)
                raise RuntimeError('Owned profiler group timed out; inspect saved log, do not replay')
        report['device_exit_code']=rc
        assert rc==0,'Profiler worker failed; inspect saved device.log before retry'
        data=json.loads((run/'summary.json').read_text())
        assert set(data)=={m+'_bs'+str(b) for m in ('v1','v2') for b in (32,64,128)}
        report['cases']={}
        for key,case in data.items():
            ep=case['roles']['endpoint']['slow_card'];tr=case['roles']['transit']['slow_card']
            report['cases'][key]=dict(rank=case['slow_rank'],
                kernel=[round(case['kernel'][k],2) for k in ('plain_slow10','diag_slow10','diag_envelope_slow')],
                ep=[ep[k][1] for k in ('init','send','phase2','probe','empty_probe','barrier')],
                tr=[tr[k][1] for k in ('init','first_ready','total','probe','empty_probe','barrier')],
                ready=[case['readiness'][k] for k in ('partial_later','raw_later','same_probe','partial_minus_raw_us')])
        report['status']='PASS'
    except Exception as exc:
        report.update(status='FAIL',error=type(exc).__name__+': '+str(exc)[-300:])
    finally:
        report['post']=check_cards_idle()
        if not report['post']['idle16']:report['status']='FAIL'
        state.write_text(json.dumps(report,indent=2))
    out=json.dumps(report,ensure_ascii=True,separators=(',',':'))
    assert len(out.encode())<3100,'Summary too large; evidence retained in receipt'
    print(out)
    return 0 if report['status']=='PASS' else 1

if __name__=='__main__':sys.exit(main())
