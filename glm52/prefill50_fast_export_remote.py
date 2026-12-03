"""Validate a private analyzer hook, then export one copied profile in foreground."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
WORK = RUN / 'fast-export-1'
ANALYSIS = Path('/usr/local/Ascend/cann-9.2.2/tools/profiler/profiler_tool/analysis')
PYTHON = '/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3'
receipt = json.loads((RUN / 'launch-receipt.json').read_text())
boot = hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest()
assert boot == receipt['boot_sha256']
proof = json.loads((RUN / 'frequency-probe-1.json').read_text())
assert proof['status'] == 'PASS' and proof['equivalence_cases'] >= 47000
assert proof['candidate_sha256'] == hashlib.sha256(candidate_source.encode()).hexdigest()
assert not proof['source_scan']['limit_hit']
assert not any(row['kind'] != 'assignment' for row in proof['frequency_history_writers'])
source_file = ANALYSIS / 'mscalculate/aic/pmu_calculator.py'
source_hash = hashlib.sha256(source_file.read_bytes()).hexdigest()
assert hashlib.sha256(source_file.read_text().encode()).hexdigest() == proof['original_text_sha256']
driver = RUN / 'parallel-export-driver-1.py'
assert hashlib.sha256(driver.read_bytes()).hexdigest() == '0b38714f3402dbf0f2e61659dd628b05eb6f02cf30186ee39b3f8c7dfc4d4546'
spec = importlib.util.spec_from_file_location('export_helpers', driver)
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)
assert shutil.disk_usage(RUN).free > 30 * 1024 ** 3
WORK.mkdir(exist_ok=False, mode=0o700)
state = {'status': 'PREPARING', 'kernel_launch': False, 'pid': os.getpid(), 'boot_sha256': boot, 'started_unix': time.time(), 'installed_source_raw_sha256': source_hash, 'candidate_sha256': proof['candidate_sha256'], 'legacy_exporters_stopped': False}


def save():
    temporary = WORK / 'status.tmp'
    temporary.write_text(json.dumps(state))
    temporary.replace(WORK / 'status.json')


save()
hook = WORK / 'hook'
hook.mkdir(mode=0o700)
(hook / 'sitecustomize.py').write_text(hook_source)
(hook / 'prefill50_frequency_lookup.py').write_text(candidate_source)
assert hashlib.sha256((hook / 'prefill50_frequency_lookup.py').read_bytes()).hexdigest() == proof['candidate_sha256']
check = "from types import SimpleNamespace\nfrom mscalculate.aic.pmu_calculator import PmuCalculator\nf=PmuCalculator._get_current_freq\nassert getattr(f,'_glm52_indexed_frequency',False)\nx=SimpleNamespace(freq_data=[(1,100),(1,200),(2,0)],_freq=1200000000)\nassert f(x,0)==1200000000 and f(x,1)==200000000 and f(x,2)==1200000000\nprint('PRIVATE_HOOK_PASS')\n"
setup = 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1\nexport PYTHONDONTWRITEBYTECODE=1\nexport PYTHONPATH="$1:$2:${PYTHONPATH:-}"\nexec "$3" -c "$4"'
check_run = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', setup, 'bash', str(hook), str(ANALYSIS), PYTHON, check], capture_output=True, timeout=40)
(WORK / 'hook-check.stdout').write_bytes(check_run.stdout)
(WORK / 'hook-check.stderr').write_bytes(check_run.stderr)
assert check_run.returncode == 0 and b'PRIVATE_HOOK_PASS' in check_run.stdout, 'Private analyzer hook validation failed'
state['hook_check'] = 'PASS'
save()
sources = sorted((RUN / 'app-profile').glob('PROF_*'))
assert len(sources) == 8
source = sources[0]
target = WORK / source.name
counts = {'hardlinked_files': 0, 'copied_files': 0, 'raw_bytes': 0}


def copy(original, destination):
    path = Path(original)
    size = path.stat().st_size
    counts['raw_bytes'] += size
    if size >= 1024 * 1024 and path.suffix not in ('.json', '.log'):
        os.link(original, destination)
        counts['hardlinked_files'] += 1
    else:
        shutil.copy2(original, destination)
        counts['copied_files'] += 1
    return destination


def ignore(directory, names):
    return [name for name in names if name in ('sqlite', 'mindstudio_profiler_output', 'mindstudio_profiler_log', 'summary', 'timeline') or name.endswith('.db') or '.db-' in name]


shutil.copytree(source, target, copy_function=copy, ignore=ignore)
state.update(profile=str(target), source_profile=str(source), copies=counts, status='EXPORTING', export_started_unix=time.time())
save()
command = 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1\nexport PYTHONDONTWRITEBYTECODE=1\nexport PYTHONPATH="$1:$2:${PYTHONPATH:-}"\nexec /usr/local/Ascend/cann-9.2.2/bin/msprof --export=on --type=db --output="$3"'
with (WORK / 'export.log').open('wb') as log:
    child = subprocess.Popen(['/bin/bash', '--noprofile', '--norc', '-c', command, 'bash', str(hook), str(ANALYSIS), str(target)], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    identity = helpers.process(child.pid)
    assert identity and identity['sid'] == child.pid
    state.update(export_pid=child.pid, export_pgid=child.pid, export_start_ticks=identity['ticks'])
    save()
    try:
        code = child.wait(timeout=3500)
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            members = [row for path in Path('/proc').glob('[0-9]*') if (row := helpers.process(int(path.name))) and row['sid'] == child.pid]
            for row in members:
                helpers.signal_same(row, sig)
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        code = child.poll()
        state['deadline_hit'] = True
    state['exit_code'] = code
state['databases'] = helpers.exported_databases(target)
state['hook_receipts'] = [json.loads(p.read_text()) for p in sorted((hook / 'receipts').glob('*.json')) if p.stat().st_mtime >= state['export_started_unix']]
state['installed_source_unchanged'] = hashlib.sha256(source_file.read_bytes()).hexdigest() == source_hash
state['remaining_export_processes'] = len([row for path in Path('/proc').glob('[0-9]*') if (row := helpers.process(int(path.name))) and row['sid'] == child.pid])
state['elapsed_export_seconds'] = time.time() - state['export_started_unix']
state['status'] = 'PASS' if code == 0 and len(state['databases']) == 1 and state['databases'][0]['communication_ops'] > 0 and state['hook_receipts'] and state['installed_source_unchanged'] and state['remaining_export_processes'] == 0 else 'FAIL'
state['finished_unix'] = time.time()
save()
output = json.dumps(state)
assert len(output.encode()) < 16000
print(output)
assert state['status'] == 'PASS', 'Private fast export failed; inspect saved task state'
