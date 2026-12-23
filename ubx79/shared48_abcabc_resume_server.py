"""仅恢复因设备占用而尚未开始的 ABCABC 用例。"""
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import fcntl
from pathlib import Path

root = Path('/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG')
revision = '6551c92e40c857e4a1a4d7de9c6320902665d302'
devices = [0, 4, 8, 12]
script = root / 'shared_jetty48_abcabc_wqe16_server.py'
assert hashlib.sha256(script.read_bytes().replace(b'\r\n', b'\n')).hexdigest() == '4dbd180849237b145e1ed2b84a83a4d45a01b39874d35bfebdcfc4349b816e8f'
sys.path.insert(0, str(root))
import shared_jetty48_abcabc_wqe16_server as runner
assert runner.ROOT == root and runner.REVISION == revision
assert runner.EXPECTED == {1536:{16:288}} and runner.PATHS == {'same_zone_across_4p':devices}
assert json.loads((root/'build-status.json').read_text()) == {'configure':0,'compile':0}
matrix = runner.MATRIX
case = matrix / 'same_zone_across_4p/wqe16/tokens1536'
result_file = case/'result.json'
# 同一目录只允许一个恢复进程；先确认上次退出发生在分配 attempt 和启动校准之前。
lock = (root/'deployment.json').open('r')
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
manifest = json.load(lock)
assert manifest['revision'] == revision
for file,digest in manifest['files'].items():
    assert hashlib.sha256((root/'source'/file).read_bytes()).hexdigest() == digest
artifacts = json.loads((root/'build-artifacts.json').read_text())
assert set(artifacts) == {'ubx_ep16_first_hop','ubx_ep16_first_hop.o','ubx_clock_calibrate','ubx_clock_wait.o'}
for file,digest in artifacts.items():
    assert hashlib.sha256((root/'build'/file).read_bytes()).hexdigest() == digest
def preflight():
    assert not result_file.exists() and not (matrix/'current-attempt.json').exists()
    assert not (matrix/'verified-results.json').exists() and not list(case.glob('attempt-*'))
    state = json.loads((matrix/'phase-state.json').read_text())
    assert state['state']=='RUNNING' and not Path('/proc',str(state['pid'])).exists(), 'prior runner may still be active'
    for proc in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            if str(root).encode() in proc.read_bytes():
                raise RuntimeError('Previous test process still present: '+proc.parent.name)
        except (FileNotFoundError,ProcessLookupError,PermissionError):
            continue

preflight()
start=time.monotonic()
stable=0
while True:
    busy={}
    for device in devices:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
        assert p.returncode==0,'NPU query failed'
        pids=re.findall(r'Process id\s*:\s*(\d+)',p.stdout)
        assert pids or 'No process in device' in p.stdout, 'Unknown device state'
        if pids:
            busy[device]=[]
            for pid in pids[:6]:
                try: name=Path(os.readlink('/proc/'+pid+'/exe')).name
                except OSError: name='unavailable'
                busy[device].append([int(pid),name])
    stable=0 if busy else stable+1
    elapsed=round(time.monotonic()-start,1)
    print(json.dumps(dict(wait_s=elapsed,busy=busy,stable=stable)),flush=True)
    if stable>=2: break
    if elapsed>=480: raise RuntimeError('Waiting for free cards timed out: '+json.dumps(busy))
    time.sleep(5 if busy else 2)
preflight()
runner.main()
v=json.loads(result_file.read_text())
assert v['sq_order']=='ABCABC' and v['wqes_per_rank']==288 and v['tokens_per_wqe']==16
assert v['tokens_per_peer']==1536 and v['tokens_per_jetty_per_peer']==32 and v['wqes_per_jetty']==6
assert v['payload_verified'] and v['worker_exit_checked'] and v['queue_alias_verified']
assert v['metric']=='doorbell_to_tail_cqe_poll' and v['total_send_bytes']==75497472
assert v['jettys_created_per_rank']==v['jettys_active_per_rank']==48
assert v['revision']==revision and v['measured']==50 and v['warmup']==10
assert [r['device'] for r in v['per_rank']]==devices
print(json.dumps(dict(requested_case_passed=True,revision=revision,reused_verified_build=True,workspace=str(root),
                      artifact_sha256=artifacts,wait_seconds=elapsed,cases=[v])))
