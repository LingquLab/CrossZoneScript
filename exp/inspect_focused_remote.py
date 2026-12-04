"""只读提取隔离构建的首个具体错误及相关残留状态。"""
import json
from pathlib import Path
import re
import subprocess

root = Path('/home/c00996840/ai/exp')
receipt = json.loads((root / 'run/scripts/pr1-clock-focused-build-result.json').read_text())
assert receipt['status'] == 'failed' and receipt['failed_stage'] == 'compile_original_clock_bindings'
path = Path(receipt['log'])
assert path.parent == root / 'run/scripts' and path.name.startswith('pr1-clock-focused-build-')
lines = path.read_text(errors='replace').splitlines()
selected = [line[:380] for line in lines if re.search(r'Error|Exception|error|failed|Traceback|No such|cannot|undefined', line)
            and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
p = subprocess.run(['ps', '-eo', 'pid=,args='], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
assert p.returncode == 0
active = [int(line.strip().split(None, 1)[0]) for line in p.stdout.decode().splitlines()
          if str(root / '.exp-validation/clock-focused') in line
          and any(word in line for word in ('setup.py', 'cc1plus', 'build_ext', 'ninja'))]
print(json.dumps(dict(status='passed', inspection_complete=True, read_only=True,
                      prior_status=receipt['status'], failed_stage=receipt['failed_stage'],
                      log=str(path), error_lines=selected[:3] + selected[-5:],
                      last_log_lines=[line[:280] for line in lines[-6:]
                                      if not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)],
                      active_build_pids=active,
                      native_artifacts=[str(p) for p in (root / '.exp-validation/clock-focused/site').rglob('*.so')],
                      npu_tests_run=False)))
