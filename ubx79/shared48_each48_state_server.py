"""只读核查被 SIGKILL 中断的单档测试，不重启、不结束任何进程。"""
import collections
import hashlib
import json
import os
import pathlib
import re
import subprocess

ROOT = pathlib.Path('/root/ubx79-shared48-each48-e730d83-tCvcPdMf')
REVISION = 'e730d837f5d93eb9431901a3469c071ad6ec3921'
assert json.loads((ROOT/'deployment.json').read_text())['revision'] == REVISION
matrix = ROOT/'shared-jetty48-each48-wqe16-across-matrix'
output = dict(read_only=True, workspace=str(ROOT), revision=REVISION)
output['build_status'] = json.loads((ROOT/'build-status.json').read_text())
artifacts = json.loads((ROOT/'build-artifacts.json').read_text())
assert all(hashlib.sha256((ROOT/'build'/name).read_bytes()).hexdigest() == digest for name,digest in artifacts.items())
output['artifact_hashes_verified'] = artifacts
for name in ['phase-state.json','current-attempt.json','verified-results.json']:
    f = matrix/name
    output[name] = json.loads(f.read_text()) if f.is_file() else None
current = output['current-attempt.json']
if current:
    attempt = pathlib.Path(current['attempt'])
    assert attempt.is_relative_to(matrix)
    receipt = attempt/'receipt.json'
    output['receipt'] = json.loads(receipt.read_text()) if receipt.exists() else None
    controller = attempt/'controller.log'
    lines = controller.read_text(errors='replace').splitlines() if controller.exists() else []
    output['controller_line_count'] = len(lines)
    output['controller_tail'] = [v[:600] for v in lines[-5:]]
    summaries = []
    for f in attempt.rglob('summary.json'):
        v = json.loads(f.read_text())
        summaries.append(dict(path=str(f.relative_to(attempt)), passed=v.get('passed'), measured=v.get('measured'), tokens=v.get('tokens_per_peer')))
    output['summaries'] = summaries
    output['timing_samples'] = {str(f.relative_to(attempt)):sum(1 for _ in f.open()) for f in attempt.rglob('*.timings.jsonl')}
    logs = []
    for f in sorted(attempt.rglob('*.log')):
        if not (f.name.startswith('rank') or f.name.startswith('local')): continue
        lines = f.read_text(errors='replace').splitlines()
        errors = [v[:500] for v in lines if any(tag in v for tag in ['[ERROR]','[error]','507033','set device:','RuntimeError','Traceback'])]
        init = [v[:240] for v in lines if any(tag in v for tag in ['InitUDMA success','TileXRCommInit','AllGather','listening!'])]
        logs.append(dict(path=str(f.relative_to(attempt)), line_count=len(lines), errors=errors[:3], progress=init[-2:], tail=[v[:300] for v in lines[-2:]]))
    output['rank_and_calibration_logs'] = logs
processes = []
for proc in pathlib.Path('/proc').iterdir():
    if not proc.name.isdigit(): continue
    try:
        args = (proc/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
        # stdin 只读诊断不含目标路径；只选择此工作目录内的原主控/校时/worker。
        if not any(str(ROOT) in arg for arg in args): continue
        stat = (proc/'stat').read_text().rsplit(')',1)[1].split()
        processes.append(dict(pid=int(proc.name), parent=int(stat[1]), state=stat[0], exe=os.readlink(proc/'exe')))
    except (FileNotFoundError, ProcessLookupError, PermissionError): pass
output['remaining_task_processes'] = processes
occupancy = []
for device in [0,4,8,12]:
    p = subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    occupancy.append(dict(device=device, query_exit=p.returncode, pids=[int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)], idle='No process in device' in p.stdout))
output['occupancy'] = occupancy
p = subprocess.run(['dmesg','--color=never'],capture_output=True,text=True,timeout=12)
output['kernel_query_exit'] = p.returncode
output['matching_kernel_kill_lines'] = [v[:500] for v in p.stdout.splitlines() if ('1161231' in v or '1161361' in v) and any(s in v.lower() for s in ['kill','oom','memory'])][-4:]
assert len(json.dumps(output).encode()) < 16000
print(json.dumps(output))
