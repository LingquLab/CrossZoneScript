"""只读核对 EP64 首次 JIT 失败及编译器诊断，不重启测试。"""
import json
from pathlib import Path
import re
import subprocess

root = Path('/home/c00996840/ai/exp')
receipt = json.loads((root / 'run/scripts/clock-ep64-run-result.json').read_text())
assert receipt['status'] == 'failed' and receipt['run_id'] == 'clock-pr1-ep64-20261204_203805'
assert receipt['tests_started'] and receipt['ranks_reported'] == 64 and receipt['ranks_passed'] == 0
output = root / 'run' / receipt['run_id']
rows = [json.loads(p.read_text()) for p in sorted(output.glob('rank-*.json'))]
log = output / 'torchrun.log'
text = log.read_text(errors='replace')
lines = text.splitlines()
diagnostics = list(dict.fromkeys(line[:700] for line in lines
    if re.search(r'fatal error:|\berror:|unknown argument|unsupported option|not found|undefined reference|cannot find', line)
    and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)))
commands = list(dict.fromkeys(line[:1800] for line in lines
    if ('bisheng' in line or 'ld.lld' in line) and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)))
temporaries = root / '.exp-validation/jit-clock-pr1/tmp'
artifacts = []
if temporaries.is_dir():
    for folder in sorted(temporaries.iterdir())[:2]:
        if folder.is_dir():
            artifacts.append(dict(folder=str(folder), files=[p.name for p in folder.iterdir() if p.is_file()][:12]))
p = subprocess.run(['ps', '-eo', 'pid=,args='], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
assert p.returncode == 0
active = [int(line.strip().split(None, 1)[0]) for line in p.stdout.decode().splitlines()
          if str(root / '.exp-validation/clock-focused') in line
          and any(word in line for word in ('torch.distributed.run', 'clock_bench.py', 'node_runner.py'))]
print(json.dumps(dict(status='passed', inspection_complete=True, read_only=True,
                      run_id=receipt['run_id'], stages=sorted({r['stage'] for r in rows}),
                      diagnostics=diagnostics[:6], compiler_commands=commands[:2],
                      saved_jit_files=artifacts, active_benchmark_pids=active,
                      all_64_devices_idle_after_recorded=receipt['all_64_devices_idle_after'],
                      npu_tests_restarted=False)))
