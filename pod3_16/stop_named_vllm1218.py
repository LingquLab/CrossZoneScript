"""仅在58/59终止进程名以VLLMWorker_DP开头的worker，其他Python进程保持运行。"""
import argparse
import concurrent.futures as cf
import fcntl
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess as sp
import time

ROOT = Path('/home/cyj/combine32-compare')
RECIPE = ROOT / 'pod3abefretry1218/ep16/recipe'


def named_worker(pid):
    path = Path('/proc') / str(pid)
    comm = (path / 'comm').read_text().strip()
    argv0 = (path / 'cmdline').read_bytes().split(b'\0', 1)[0].decode(errors='replace')
    return comm.startswith('VLLMWorker_DP') or os.path.basename(argv0).startswith('VLLMWorker_DP')


def run(node):
    assert node in (58, 59)
    interface = sp.run(['ip','-j','addr','show','dev','bond0.700'],capture_output=True,text=True,timeout=10)
    assert interface.returncode == 0
    assert any(item['local']=='7.248.102.'+str(node) for row in json.loads(interface.stdout)
               for item in row['addr_info'] if item['family']=='inet'), 'VLLM_CLEANUP_WRONG_HOST'
    case = ROOT / 'sentinel-16p-bs256-pod3abefretry1218-tokenmajor-perf-mte'
    assert not case.exists(), 'SAVED_RETEST_CASE_REQUIRES_INSPECTION'
    descriptors = {}; sent = []; forced = []
    try:
        for path in Path('/proc').iterdir():
            if not path.name.isdigit() or int(path.name) in (1,os.getpid(),os.getppid()):
                continue
            try:
                args = (path/'cmdline').read_bytes().split(b'\0')
                assert not any(str(RECIPE/name).encode() in args for name in
                    ('controller1217.py','rank_offset_host1217.py','rank_offset_entry1217.py','abba_pushonly_bench.py')), 'RETEST_PROCESS_ALREADY_ACTIVE'
                pid = int(path.name)
                if not named_worker(pid):
                    continue
                descriptor = os.pidfd_open(pid)
                descriptors[pid] = descriptor
                assert named_worker(pid), 'VLLM_PROCESS_LABEL_CHANGED'
                executable = os.readlink(path/'exe')
                assert not executable.startswith(('/usr/sbin/','/sbin/','/usr/lib/systemd/','/usr/local/Ascend/driver/')), 'VLLM_LABEL_ON_SYSTEM_SERVICE'
            except (FileNotFoundError,PermissionError,ProcessLookupError):
                continue
        for pid,descriptor in descriptors.items():
            try:
                signal.pidfd_send_signal(descriptor,signal.SIGTERM);sent.append(pid)
            except ProcessLookupError:
                pass
        deadline = time.monotonic()+5
        while time.monotonic()<deadline and any(not select.select([fd],[],[],0)[0] for fd in descriptors.values()):
            time.sleep(.25)
        for pid,descriptor in descriptors.items():
            if not select.select([descriptor],[],[],0)[0]:
                try:signal.pidfd_send_signal(descriptor,signal.SIGKILL);forced.append(pid)
                except ProcessLookupError:pass
        deadline = time.monotonic()+3
        while time.monotonic()<deadline and any(not select.select([fd],[],[],0)[0] for fd in descriptors.values()):
            time.sleep(.25)
    finally:
        for descriptor in descriptors.values():os.close(descriptor)
    def query(device):
        state='unknown'
        try:
            result=sp.run(['timeout','7s','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=9)
            if result.returncode==0:
                if re.search(r'Process id\s*:\s*\d+',result.stdout,re.I):state='busy'
                elif 'No process in device.' in result.stdout:state='idle'
        except (OSError,sp.TimeoutExpired):pass
        return state
    with cf.ThreadPoolExecutor(max_workers=4) as pool:states=list(pool.map(query,range(8)))
    descriptor=None;lock_state='unknown'
    try:
        descriptor=os.open('/tmp/megamoe-eight-npu.lock',os.O_RDONLY|os.O_NOFOLLOW)
        try:fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB);lock_state='available'
        except BlockingIOError:lock_state='held'
    except FileNotFoundError:lock_state='absent'
    except OSError:pass
    finally:
        if descriptor is not None:os.close(descriptor)
    result=dict(stage='NAMED_VLLM_WORKERS_CLEARED',node=node,selected_pids=sorted(descriptors),
                sigterm_pids=sent,sigkill_pids=forced,ordinary_python_processes_signalled=0,
                idle=states.count('idle'),busy=states.count('busy'),unknown=states.count('unknown'),
                host_lock=lock_state,wait_for_idle=states.count('idle')!=8 or lock_state not in ('available','absent'),new_npu_tests=0)
    (RECIPE.parent/f'vllm-cleanup-node{node}.json').write_text(json.dumps(result,indent=2))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--node',type=int,choices=(58,59),required=True)
    args=parser.parse_args();print(json.dumps(run(args.node),separators=(',',':')),flush=True)
