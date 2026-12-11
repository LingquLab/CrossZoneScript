"""Read the retained attempt 11; do not repeat probes, calibrations, kernels or cleanup."""
from collections import Counter
import json
from pathlib import Path
import re
import socket

assert socket.gethostname()=='root-184'
root=Path('/root/ubx-ep16-urma-ccfe74629aad');case=root/'bs512-full-rdma31.5-11'
result={'host':'root@90.90.93.184','hostname':socket.gethostname(),'read_only':True,
        'recovery_npu_work_launched':False,'probes_repeated':False,'evidence':str(case),
        'attempt12_exists':(root/'bs512-full-rdma31.5-12').exists()}
receipt=root/(case.name+'-receipt.json')
result['receipt_exists']=receipt.is_file()
if receipt.is_file():
    row=json.loads(receipt.read_text())
    result['receipt']={name:row.get(name) for name in ('phase','error','test_passed','clock_models',
        'verified_rounds_per_rank','worker_error_patterns','diagnostic_only','qp_timeout_probe',
        'first_warmup_only','cooldown','path_warmup_enabled')}
warm=case/'path-warmup.json'
result['warmup_record_exists']=warm.is_file()
if warm.is_file():
    assert warm.stat().st_size<64000
    result['warmup']=json.loads(warm.read_text())
summary=case/'task-launch-audit-summary.json'
if summary.is_file():
    row=json.loads(summary.read_text())
    result['audit']={name:row.get(name) for name in ('collection_complete','task_records_per_rank',
        'submitted_rounds_per_rank','qp_query_count','qp_query_status_counts','queue_state_count',
        'profile_status_counts','qp_observed_timeouts')}
patterns=Counter();examples=[]
for rank in range(16):
    worker=case/f'rank{rank}/worker.log'
    if not worker.is_file():continue
    lines=worker.read_bytes()[-256000:].decode(errors='replace').splitlines()
    errors=[line.strip()[:260] for line in lines if re.search(r'error|failed|timeout|invalid|coordinator|probe|warmup',line,re.I)]
    patterns.update(errors[-3:])
    if errors and len(examples)<4:examples.append({'rank':rank,'errors':errors[-3:]})
result['worker_error_patterns']=dict(patterns.most_common(8));result['worker_examples']=examples
controller=root/(case.name+'-controller.log')
if controller.is_file():
    lines=controller.read_bytes()[-256000:].decode(errors='replace').splitlines()
    result['controller_errors']=[line.strip()[:260] for line in lines
        if re.search(r'Traceback|Error|assert|warmup|route|ping|failed',line,re.I)][-8:]
active=[]
expected='/root/ubx-ep16-task-audit-66f0ddf9bb7c/host-build/ubx_dispatch_hardware_ep16'
for process in Path('/proc').iterdir():
    if not process.name.isdecimal():continue
    try:
        if str((process/'exe').resolve())!=expected:continue
        command=(process/'cmdline').read_bytes().split(b'\0')
        if not any(part.startswith((str(case)+'/rank').encode()) for part in command):continue
        status=(process/'status').read_text()
        state=re.search(r'^State:\s+(\w+)',status,re.M)
        active.append({'pid':int(process.name),'state':state[1] if state else None})
    except (OSError,RuntimeError):continue
result['active_attempt11_workers']=active
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<20000
(root/'bs512-path-warm-failure-summary.json').write_text(output)
print(output)
