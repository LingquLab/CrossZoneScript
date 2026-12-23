"""只处理四张目标卡上仍占用设备的测试 worker。和续测脚本使用同一把锁。"""
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time

root=Path('/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG')
matrix=root/'shared-jetty48-abcabc-wqe16-across-matrix'
devices=(0,4,8,12)
revision='6551c92e40c857e4a1a4d7de9c6320902665d302'
def occupancy():
    occupied={}
    for dev in devices:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(dev)],capture_output=True,text=True,timeout=6)
        ids=[int(i) for i in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
        assert p.returncode==0 and (ids or 'No process in device' in p.stdout)
        occupied[dev]=ids
    return occupied

def identify(pid):
    d=Path('/proc',str(pid))
    try:
        stat=(d/'stat').read_text().rsplit(')',1)[1].split()
        exe=d.joinpath('exe').readlink()
        cwd=d.joinpath('cwd').readlink()
        args=(d/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
        group=(d/'cgroup').read_text()
    except (OSError,IndexError):
        return None
    allowed=False
    if '/hccl_test/bin/' in str(exe) and exe.name.endswith('_test'):
        allowed=True
    if exe.name.startswith('python') and str(cwd).endswith('/testscript') and len(args)>1:
        allowed=any(a.endswith('.py') for a in args[1:]) and '-c' not in args
    if pid<=1 or pid in protected or str(root) in ' '.join(args+[str(cwd),str(exe)]) or '/system.slice/' in group:
        allowed=False
    return {'pid':pid,'start':stat[19],'name':exe.name,'allowed':allowed}

protected=set()
pid=os.getpid()
while pid>1 and pid not in protected:
    protected.add(pid)
    pid=int(Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()[1])

def release():
    with (root/'deployment.json').open() as lock:
        assert json.load(lock)['revision']==revision
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: return {'skipped':'runner active','devices':occupancy()}
        if (matrix/'current-attempt.json').exists() or list(matrix.glob('same_zone_across_4p/wqe16/tokens1536/attempt-*')) or (matrix/'verified-results.json').exists():
            return {'skipped':'attempt already started'}
        first=occupancy()
        result={'devices_before':first,'signals':[],'observed':[]}
        candidates={}
        for pid in sorted(set(sum(first.values(),[]))):
            info=identify(pid)
            if info is None: continue
            result['observed'].append(info)
            if not info['allowed']: continue
            try: fd=os.pidfd_open(pid)
            except ProcessLookupError: continue
            if identify(pid)==info: candidates[pid]=(fd,info)
            else: os.close(fd)
        audit=root/'abcabc-release-audit.jsonl'
        for sig in (signal.SIGTERM,signal.SIGKILL):
            if not candidates: break
            current=set(sum(occupancy().values(),[]))
            sent={}
            for pid,(fd,info) in candidates.items():
                if pid not in current or identify(pid)!=info: continue
                item=dict(info,signal=sig.name,time=time.time())
                with audit.open('a') as out:
                    out.write(json.dumps(item)+'\n')
                    out.flush()
                    os.fsync(out.fileno())
                try: signal.pidfd_send_signal(fd,sig)
                except ProcessLookupError: continue
                result['signals'].append(item)
                sent[pid]=(fd,info)
            candidates=sent
            if sent: time.sleep(4 if sig==signal.SIGTERM else 2)
        result['devices_after']=occupancy()
        return result
print(json.dumps(release()))
