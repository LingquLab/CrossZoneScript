"""修复退出策略，先用一次最小 NPU 初始化核对回收。"""
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess as sp
import sys

import cleanup_image
import runtime_anchor

ROOT=Path('/home/cyj/combine32-compare')
RUNTIME=Path('/home/cyj/verified32-sentinel/run-image.sh')


def main():
    text=RUNTIME.read_text()
    before=runtime_anchor.snapshot()
    print(json.dumps(dict(runtime_resource_before=before)),flush=True)
    hook='python3 /home/cyj/combine32-compare/recipe/runtime_anchor.py --quiet || exit $?'
    if hook not in text:
        lines=text.splitlines()
        assert lines[0].startswith('#!')
        lines.insert(1,hook)
        text='\n'.join(lines)+'\n'
    overlay='mount -n --make-rprivate "$root"'
    if overlay not in text:
        lines=text.splitlines()
        indexes=[i for i,line in enumerate(lines) if line.startswith('mount -t overlay ') and line.endswith('"$root"')]
        assert len(indexes)==1,'OVERLAY_START_CONTEXT'
        lines.insert(indexes[0]+1,overlay)
        text='\n'.join(lines)+'\n'
    bind='    mount --bind "$source" "$root$destination"'
    private='    mount -n --make-rprivate "$root$destination"'
    if private not in text:
        sites=text.count(bind)
        assert 0<sites<=8,'BIND_FUNCTION_CONTEXT'
        print(json.dumps(dict(runtime_bind_sites=sites)),flush=True)
        text=text.replace(bind,bind+'\n'+private)
    assert sp.run(['bash','-n'],input=text,text=True,capture_output=True).returncode==0
    RUNTIME.write_text(text)
    print(json.dumps(dict(anchor_prepare=runtime_anchor.prepare())),flush=True)
    old='        rm -rf -- "$stage"'
    new='        if [[ ! -f "$stage/.deferred-cleanup.json" ]]; then rm -rf -- "$stage"; fi'
    if old in text:
        assert text.count(old)==1
        text=text.replace(old,new)
        assert sp.run(['bash','-n'],input=text,text=True,capture_output=True).returncode==0
        RUNTIME.write_text(text)
    else:assert new in text,'UNEXPECTED_CLEANUP_BODY'
    pattern=re.compile(r'^(/home/cyj/verified32-sentinel/\.image-run\.[^/]+)(?:/|$)')
    stages=sorted({m.group(1) for line in Path('/proc/self/mountinfo').read_text().splitlines() if (m:=pattern.match(line.split()[4]))})
    for name in stages:
        stage=Path(name);result=cleanup_image.cleanup(stage)
        print(json.dumps(dict(stale_cleanup=result)),flush=True)
        assert result['after']==0,'STILL_MOUNTED'
        if not result.get('retain_directory',False):shutil.rmtree(stage)
    states=[]
    for device in range(8):
        r=sp.run(['timeout','5','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=7)
        states.append('idle' if r.returncode==0 and 'No process in device.' in r.stdout and not re.search(r'Process id\s*:\s*\d+',r.stdout) else 'busy_or_unknown')
    if set(states)!={'idle'}:
        print(json.dumps(dict(runtime_ready=True,probe='SKIPPED_NOT_IDLE',occupancy=states)))
        return 0
    probe='import torch,torch_npu; torch.npu.set_device(0); x=torch.ones(1,device="npu"); torch.npu.synchronize(); assert x.item()==1; print("NPU_INIT_PROBE_OK",flush=True)'
    script='set -eo pipefail\nsource /home/cyj/verified32-sentinel/env.sh\npython3 -c '+shlex.quote(probe)
    counts=[]
    for number in range(2):
        log=ROOT/'logs'/('runtime-exit-probe'+str(number)+'.log')
        with log.open('w') as output:r=sp.run(['bash',str(RUNTIME),'/bin/bash','-c',script],stdout=output,stderr=sp.STDOUT,timeout=120)
        lines=log.read_text(errors='replace').splitlines()
        evidence=[line[:1500] for line in lines if line.startswith(('NPU_INIT_PROBE_OK','{"image_cleanup"','IMAGE_CLEANUP','mount:','{"runtime_anchor_error"'))]
        remaining=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
        state=runtime_anchor.snapshot()
        counts.append(state['task_mounts'])
        print(json.dumps(dict(runtime_probe_exit=r.returncode,temporary_mounts=remaining,evidence=evidence,mount_count=state['mounts'],task_mount_count=counts[-1])))
        assert r.returncode==0 and remaining==0,'RUNTIME_EXIT_PROBE_FAILED'
    assert counts[-1]<=counts[0],'RUNTIME_MOUNT_COUNT_GROWTH'
    print(json.dumps(dict(runtime_before=before,runtime_after=runtime_anchor.snapshot())))
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print('CLEANUP_RUNTIME_PREPARE_FAILED',type(error).__name__,str(error)[:200])
        raise SystemExit(1)
