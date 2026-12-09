"""在宿主前台执行一个窗口的只读采样；SSH断开或STOP时停止。"""
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import threading
import time

# counts.py 由蓝区固定提交的操作脚本先行拼接，不导入归档或候选代码。


def emit(message):
    print(json.dumps(message),flush=True)


stop = threading.Event()
signal.signal(signal.SIGTERM,lambda *_:stop.set())
signal.signal(signal.SIGINT,lambda *_:stop.set())
emit(dict(type='ready',host=HOST))
control = b''
while b'\n' not in control:
    chunk=os.read(sys.stdin.fileno(),65536)
    if not chunk:raise SystemExit(0)
    control+=chunk
raw,control=control.split(b'\n',1)
config = json.loads(raw)
duration = config['window_seconds']
interval = config['sample_interval_seconds']
assert 5 <= duration <= 600 and 1 <= interval <= 10
prior = config.get('devices',{})
counters = {d:DeviceCounter(prior.get(str(d))) for d in range(8)}
boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def wait_control(seconds):
    global control
    limit=time.monotonic()+max(0,seconds)
    while not stop.is_set():
        while b'\n' in control:
            line,control=control.split(b'\n',1)
            if line.strip()==b'STOP':
                stop.set()
                return True
        ready,_,_=select.select([sys.stdin.fileno()],[],[],max(0,limit-time.monotonic()))
        if not ready:return stop.is_set()
        chunk=os.read(sys.stdin.fileno(),65536)
        if not chunk:
            stop.set()
            return True
        control+=chunk
    return True


def identity(pid):
    try:
        # /proc/<pid>/stat 的comm可包含空格或括号；最后一个右括号后是field3。
        fields = Path('/proc/'+str(pid)+'/stat').read_text().rsplit(')',1)[1].split()
        birth = fields[19]
    except (OSError,IndexError):
        birth = '?'
    return boot+':'+str(pid)+':'+birth


def query(device):
    try:
        p = subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],
                           capture_output=True,timeout=min(4.0,interval))
        if p.returncode:
            return device,None,'npu_smi_nonzero'
        pids = parse_pids(p.stdout.decode('utf-8',errors='strict'),device)
        return device,[identity(pid) for pid in pids],None
    except Exception as exc:
        return device,None,type(exc).__name__


started = datetime.datetime.now(datetime.timezone.utc).isoformat()
start = time.monotonic()
deadline = start+duration
next_tick = start
attempts = 0
missed_ticks = 0
last_sample = None
error_counts = {}
with ThreadPoolExecutor(max_workers=8) as pool:
    while not stop.is_set() and next_tick < deadline:
        if wait_control(max(0,next_tick-time.monotonic())):
            break
        if time.monotonic() >= deadline:
            break
        for device,identities,error in pool.map(query,range(8)):
            counters[device].observe(identities)
            if error:error_counts[error] = error_counts.get(error,0)+1
        attempts += 1
        last_sample = datetime.datetime.now(datetime.timezone.utc).isoformat()
        emit(dict(type='sample',host=HOST,at_utc=last_sample,
                  devices={str(d):counters[d].summary() for d in range(8)},
                  state={str(d):counters[d].state() for d in range(8)},
                  sampling_attempts=attempts,missed_ticks=missed_ticks,
                  error_counts=error_counts))
        next_tick += interval
        now = time.monotonic()
        if now > next_tick:
            skipped = int((now-next_tick)//interval)
            next_tick += skipped*interval
            missed_ticks += skipped
    if not stop.is_set():
        wait_control(max(0,deadline-time.monotonic()))
emit(dict(type='final',host=HOST,started_utc=started,
    ended_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),last_sample_utc=last_sample,
    completed_window=not stop.is_set(),sampling_attempts=attempts,missed_ticks=missed_ticks,
    devices={str(d):counters[d].summary() for d in range(8)},
    state={str(d):counters[d].state() for d in range(8)},error_counts=error_counts))
