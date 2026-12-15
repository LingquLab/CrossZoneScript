"""Run one retained baseline calibrator while sampling process occupancy on devices0..15."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import traceback

root=Path(sys.argv[1]);trial=sys.argv[2];clock_install=sys.argv[3]
assert str(root)=='/root/ubx-ep16-urma-a2fbcfc164c8' and trial=='trial99001'
expected=(root/'dispatch-build/ubx_clock_calibrate').resolve()
assert expected.is_file()
observations=[];stop=threading.Event()

def sample(device):
    try:
        r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=4)
        pids=sorted({int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',r.stdout,re.I)})
        known=r.returncode==0 and bool(re.search(rf'NPU ID\s*:\s*{device}\b',r.stdout)) and (pids or 'No process in device' in r.stdout)
        holders=[]
        for pid in pids:
            try:exe=(Path('/proc')/str(pid)/'exe').resolve(strict=True)
            except FileNotFoundError:continue
            holders.append({'pid':pid,'name':exe.name,'calibrator':exe==expected})
        return {'device':device,'known':bool(known),'holders':holders}
    except Exception as error:return {'device':device,'known':False,'error':type(error).__name__,'holders':[]}

def monitor():
    with ThreadPoolExecutor(max_workers=4) as pool:
        while not stop.is_set():
            observations.append(list(pool.map(sample,range(16))))
            stop.wait(5)

monitor_thread=threading.Thread(target=monitor,daemon=True);monitor_thread.start()
output=io.StringIO();error=None
try:
    with contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
        exec(compile(ORIGINAL,'clock-calibrate-control','exec'),{'__name__':'__main__'})
except Exception as failure:
    error=type(failure).__name__+': '+str(failure)[:250]
    traceback.print_exc(file=output)
finally:
    stop.set();monitor_thread.join(timeout=25)
folder=root/('operator-full-'+trial+'-clock');folder.mkdir(exist_ok=True)
(folder/'control-run.log').write_text(output.getvalue())
foreign={};unknown=0;own=set()
for row in observations:
    for device in row:
        unknown+=not device['known']
        for holder in device['holders']:
            if holder['calibrator']:own.add(holder['pid'])
            else:foreign[(holder['pid'],device['device'])]=dict(holder,device=device['device'])
logs=[]
for rank in (0,15):
    path=folder/'clock-calibration'/f'local{rank}.log'
    if path.is_file():logs.append({'rank':rank,'tail':[s[-260:] for s in path.read_text(errors='replace').splitlines()[-5:]]})
result={'diagnostic_completed':True,'operator_launched':False,'control_revision':'a2fbcfc164c8517e9a18055ce1c77af4f424df1f',
 'calibration_passed':error is None,'error':error,'models':len(list((folder/'clock-calibration').glob('local*.model'))),
 'calibrator_sha256':hashlib.sha256(expected.read_bytes()).hexdigest(),'occupancy_samples':len(observations),
 'unknown_device_samples':unknown,'observed_calibrator_processes':len(own),'foreign_holders':list(foreign.values())[:32],
 'monitor_finished':not monitor_thread.is_alive(),'logs':logs,'evidence':str(folder)}
(folder/'control-summary.json').write_text(json.dumps(result))
print(json.dumps(result,separators=(',',':')))
