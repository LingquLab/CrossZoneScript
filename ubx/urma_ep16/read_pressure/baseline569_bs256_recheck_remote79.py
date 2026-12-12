"""Run a pinned EP16 batch on server79; optionally collect the first-doorbell diagnostic and authorized occupancy cleanup."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout,redirect_stderr
from collections import Counter
from pathlib import Path
import hashlib
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import time
import traceback

REVISION='904079d14f44ad990b995f453849021d4f528d25'
PROFILE_REVISION='416c2a3473c500fe40fb096ee57807ba634ab1c3'
RESOURCE_SHA256='e7d8e3eff62334bacb92924bc516449a20796aedcba444e3e2a3c3e12355d38a'


def round_records(path):
    rows=[];invalid=[]
    if path.is_file():
        for number,line in enumerate(path.read_text(errors='replace').splitlines(),1):
            try:rows.append(json.loads(line))
            except json.JSONDecodeError as error:
                invalid.append({'line':number,'characters':len(line),'error_pos':error.pos,'message':error.msg})
    return rows,invalid


def query(device):
    try:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=3)
    except (OSError,subprocess.TimeoutExpired) as error:
        return {'device':device,'valid':False,'pids':[],'error':type(error).__name__}
    pids=sorted({int(pid) for pid in re.findall(r'Process id\s*:\s*(\d+)',p.stdout,re.I)})
    valid=p.returncode==0 and bool(re.search(rf'NPU ID\s*:\s*{device}\b',p.stdout)) and bool(pids or 'No process in device' in p.stdout)
    return {'device':device,'valid':valid,'pids':pids}


def idle(root,label):
    # A calibrator may have exited while the driver still reports its context.
    # Recheck briefly; retain every observation and never release another task here.
    path=root/(label+'-idle-observations.json')
    assert not path.exists(),'idle observation log exists; inspect before replay'
    observations=[];empty=0;deadline=time.monotonic()+5
    while True:
        with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(query,range(16)))
        for row in rows:
            states=[]
            for pid in row['pids']:
                directory=Path('/proc')/str(pid)
                try:
                    stat=(directory/'stat').read_text();parts=stat.rsplit(') ',1)[1].split()
                    executable=(directory/'exe').resolve(strict=True)
                    states.append({'pid':pid,'exists':True,'name':stat.split(' (',1)[1].rsplit(') ',1)[0],
                                   'start':parts[19],'executable_basename':executable.name,
                                   'matches_this_calibrator':executable==root/'dispatch-build/ubx_clock_calibrate'})
                except OSError:states.append({'pid':pid,'exists':False})
            row['processes']=states
        observations.append({'epoch_ms':round(time.time()*1000),'devices':rows})
        path.write_text(json.dumps(observations))
        empty=empty+1 if all(row['valid'] and not row['pids'] for row in rows) else 0
        if empty>=2:return
        assert time.monotonic()<deadline,'devices occupied or unreadable after short recheck; see '+path.name
        time.sleep(.25)


def observe(case,build,phase):
    expected={};start=round(time.time()*1000)
    for directory in Path('/proc').iterdir():
        if not directory.name.isdecimal():continue
        try:
            if (directory/'exe').resolve()!=build/'ubx_dispatch_hardware_ep16':continue
            args=[s.decode() for s in (directory/'cmdline').read_bytes().split(b'\0') if s]
            if len(args)<7:continue
            rank,device=int(args[1]),int(args[2])
            if args[6]!=str(case/f'rank{rank}'):continue
            assert rank==device and 0<=rank<16 and device not in expected
            expected[device]=int(directory.name)
        except (OSError,ValueError):continue
    own=set(expected.values())
    with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(query,range(16)))
    for row in rows:
        row['foreign_pids']=sorted(set(row['pids'])-own)
        row['own_pid_present']=expected.get(row['device']) in row['pids']
        row['foreign_processes']=[]
        for pid in row['foreign_pids']:
            directory=Path('/proc')/str(pid)
            try:
                stat=(directory/'stat').read_text();parts=stat.rsplit(') ',1)[1].split()
                row['foreign_processes'].append({'pid':pid,'name':stat.split(' (',1)[1].rsplit(') ',1)[0],
                    'start':parts[19],'ppid':int(parts[1]),'executable_basename':(directory/'exe').resolve(strict=True).name})
            except OSError:row['foreign_processes'].append({'pid':pid,'exists':False})
    clean=len(expected)==16 and all(row['valid'] and not row['foreign_pids'] and row['own_pid_present'] for row in rows)
    result={'phase':phase,'clean':clean,'worker_count':len(expected),'devices':rows,
            'sample_start_epoch_ms':start,'sample_end_epoch_ms':round(time.time()*1000),
            'scope':'occupancy at batch boundaries; no exclusive hardware reservation'}
    (case/('occupancy-'+phase+'.json')).write_text(json.dumps(result))
    assert clean,'concurrent or unidentified NPU process at '+phase+'; discard measurement'
    return {key:result[key] for key in ('phase','clean','worker_count','sample_start_epoch_ms','sample_end_epoch_ms','scope')}


c=json.loads(sys.argv[1]);assert c['host']=='root@90.90.93.79' and socket.gethostname()=='root-79'
revision='569856ad7c03a04bf775dd9bcd2c671d2a6a6305'
assert c['revision']==revision
root=Path('/root/ubx-ep16-urma-'+revision[:12]);build=root/'dispatch-build'
assert (root/'build-revision').read_text().strip()==revision
assert (root/'build-status.txt').read_text().strip()=='complete 0'
case=root/'bs256-full-nda30-baseline-recheck-2';assert not case.exists()
idle(root,case.name+'-before-calibration')
pci_order=['0000:05:00.0','0000:35:00.0','0000:a5:00.0','0000:d5:00.0','0001:05:00.0','0001:35:00.0','0001:a5:00.0','0001:d5:00.0']
by_pci={(p/'device').resolve().name.lower():p.name for p in Path('/sys/class/infiniband').iterdir()}
nics=[by_pci[pci_order[i//2]] for i in range(16)]
port=None
for candidate in range(18000,46000,377):
 try:
  for offset in (0,23,42,64,214):
   with socket.socket() as sock:sock.bind(('127.0.0.1',candidate+offset))
  port=candidate;break
 except OSError:pass
assert port
hardware=root/'source/dispatch/dispatch-release/tests/hardware';sys.path.insert(0,str(hardware))
import run_dispatch_ep16 as runner
observations={};original_arrive=runner.Gate.arrive

def arrive(gate,row):
 if row['phase'] in ('initialized','completed'):
  with gate.condition:
   state=gate.pending.get(row['sequence'])
   if state and len(state['nodes'])==15:observations[row['phase']]=observe(case,build,row['phase'])
 return original_arrive(gate,row)
runner.Gate.arrive=arrive
original_calibrate=runner.calibrate_local;phase='clock calibration'
def calibrate(args,nics):
 global phase
 result=original_calibrate(args,nics);idle(root,case.name+'-after-calibration')
 phase='dispatch warmup and measured rounds';return result
runner.calibrate_local=calibrate
sys.argv=[str(hardware/'run_dispatch_ep16.py'),'--build',str(build),'--case-dir',str(root/'fixtures/ep16'),'--output',str(case),'--port',str(port),'--bs','256','--profile-mode','full','--warmup','10','--measured','50','--clock-install',c['clock_install'],'--rdma-two-hop-percent','30','--nics',*nics]
error=None
with (root/(case.name+'-controller.log')).open('x') as log,redirect_stdout(log),redirect_stderr(log):
 try:runner.main()
 except Exception as exc:error=type(exc).__name__+': '+str(exc);traceback.print_exc()
counts=[];errors=[]
for rank in range(16):
 rows,bad=round_records(case/f'rank{rank}/rounds.jsonl');counts.append(sum(x.get('verified') is True for x in rows))
 p=case/f'rank{rank}/worker.log'
 lines=p.read_text(errors='replace').splitlines() if p.exists() else []
 selected=[s[:400] for s in lines if re.search(r'error|fail|timeout|mismatch|set device:',s,re.I)]
 if selected:errors.append({'rank':rank,'errors':selected[-2:]})
summary=json.loads((case/'summary.json').read_text()) if (case/'summary.json').exists() else None
passed=error is None and counts==[60]*16 and bool(summary and summary.get('passed'))
result={'host':c['host'],'revision':revision,'bs':256,'rdma_percent':30,'warmup':10,'measured':50,'phase':phase,'test_passed':passed,'error':error,'verified_rounds_per_rank':counts,'worker_errors':errors,'occupancy':observations,'evidence':str(case),'summary':summary,'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
(root/(case.name+'-receipt.json')).write_text(json.dumps(result))
s=json.dumps(result,separators=(',',':'));assert len(s.encode())<12000
print(s)
raise SystemExit(0 if passed else 10)
