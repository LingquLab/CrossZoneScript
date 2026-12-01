"""Launch one owned eight-rank worker set, bound its lifetime and save correctness evidence."""
import hashlib
import json
import os
import pathlib
import re
import shlex
import signal
import subprocess
import sys
import time

alias, launch_id = sys.argv[1:]
assert alias in ('ma-0', 'ma-1', 'ma-2') and re.fullmatch(r'pair-[0-9a-f]{16}', launch_id)
node_rank = 0 if alias == 'ma-0' else 1
commit = '24db130f6d8e22595d6a71eb0455e1943e793be0'
base = pathlib.Path.home() / 'work/tilexr_moonep_validation'
runtime_root = base / 'ma-2' / commit
source, prefix = runtime_root / 'TileXR', runtime_root / 'install'
directory = base / 'ma-0' / commit / launch_id
prepared = json.loads((directory / (alias + '-prepared.json')).read_text())
assert prepared['status'] == 'PASS' and prepared['launch_id'] == launch_id
settings = json.loads((directory / 'settings.private.json').read_text())
assert settings['source_commit'] == commit and settings['launch_id'] == launch_id
config_dir = base / alias / commit / 'rootinfo-config-v1'
config_result = json.loads((config_dir / 'result.json').read_text())
config = config_dir / 'rootinfo-eid-only.json'
assert hashlib.sha256(config.read_bytes()).hexdigest() == prepared['config_sha256']
assert hashlib.sha256(pathlib.Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest() == config_result['original_sha256']
node_dir = directory / alias
node_dir.mkdir()
output = directory / 'output'
case_id = prepared['case']['case_id']
environment = os.environ.copy()
environment.update({
    'TILEXR_INSTALL_PREFIX': str(prefix),
    'TILEXR_CANN_HOME': '/usr/local/Ascend/ascend-toolkit/latest',
    'TILEXR_UDMA_ROOTINFO_PATH': str(config),
    'TILEXR_COMM_ID': settings['comm_id'],
    'TILEXR_MOONEP_BARRIER_ADDR': settings['barrier_addr'],
    'TILEXR_MOONEP_LAUNCH_ID': launch_id,
    'TILEXR_MOONEP_LAUNCH_SECRET': settings['launch_secret'],
    'TILEXR_MOONEP_BARRIER_TIMEOUT_SEC': '360',
    'TILEXR_ENABLE_UDMA': '1', 'TILEXR_ENABLE_CREDIT_IPC': '1',
    'TILEXR_UDMA_QP_ROUTE_SPEC': 'port_count:6,port_count:2',
    'TILEXR_MOONEP_DISPATCH_PEER_MODE': 'group_credit',
    'TILEXR_MOONEP_DISPATCH_GROUP_WIDTH': '16',
    'ASCEND_RT_VISIBLE_DEVICES': '0,1,2,3,4,5,6,7', 'OMP_NUM_THREADS': '1',
})
command = [sys.executable, '-m', 'tools.moonep.distributed_node', '--mode', 'benchmark',
    '--benchmark-kind', 'dispatch_hot_loop', '--cases', str(directory / 'cases.json'),
    '--case-ids', case_id, '--node-count', '2', '--node-rank', str(node_rank),
    '--local-world-size', '8', '--physical-device-count', '8', '--install-prefix', str(prefix),
    '--output-dir', str(output), '--timeout-sec', '360', '--wait-iterations', '1000000',
    '--warmup', '1', '--iterations', '1', '--dispatch-modes', 'hidden']
shell = 'set -eo pipefail\nsource /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
shell += 'source ' + shlex.quote(str(source / 'scripts/common_env.sh')) + '\n'
shell += 'export LD_LIBRARY_PATH=' + shlex.quote(str(prefix / 'lib64')) + ':${LD_LIBRARY_PATH:-}\n'
shell += 'cd ' + shlex.quote(str(source)) + '\nexec ' + shlex.join(command) + '\n'
launcher = node_dir / 'run.sh'
launcher.write_text(shell)
launcher.chmod(0o700)
log_path = node_dir / 'run.log'
timed_out, forced_cleanup = False, False
with log_path.open('wb') as log:
    process = subprocess.Popen(['bash', str(launcher)], env=environment, cwd=source,
        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        code = process.wait(timeout=450)
    except subprocess.TimeoutExpired:
        timed_out = True
        os.killpg(process.pid, signal.SIGTERM)
        try:
            code = process.wait(timeout=25)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            code = process.wait(timeout=15)


def group_alive():
    try:
        os.killpg(process.pid, 0)
        return True
    except ProcessLookupError:
        return False


if group_alive():
    forced_cleanup = True
    os.killpg(process.pid, signal.SIGTERM)
    deadline = time.monotonic() + 10
    while group_alive() and time.monotonic() < deadline:
        time.sleep(0.2)
    if group_alive():
        os.killpg(process.pid, signal.SIGKILL)
termination_confirmed = not group_alive()
ranks = []
for rank in range(node_rank * 8, (node_rank + 1) * 8):
    result_file = output / case_id / f'rank_{rank}' / 'result.json'
    if result_file.exists():
        data = json.loads(result_file.read_text())
        ranks.append({key: data.get(key) for key in (
            'rank', 'status', 'validation', 'failure_reason', 'topology', 'launch_id')})
passed = code == 0 and not timed_out and termination_confirmed and not forced_cleanup
passed = passed and len(ranks) == 8 and [r['rank'] for r in ranks] == list(range(node_rank * 8, (node_rank + 1) * 8))
passed = passed and all(r['status'] == 'passed' and r['failure_reason'] is None
    and r['validation']['passed'] and r['validation']['dispatch_hidden_exact']
    and all(r['validation']['checks'].values()) and r['launch_id'] == launch_id for r in ranks)
passed = passed and all(r['topology']['global_world_size'] == 16
    and r['topology']['node_count'] == 2 and r['topology']['node_rank'] == node_rank
    and r['topology']['local_world_size'] == 8 and r['topology']['ranks_per_device'] == 1
    and not r['topology']['oversubscribed'] for r in ranks)
complete_file = output / f'node_{node_rank}_complete.json'
passed = passed and complete_file.exists()
result = {'status': 'PASS' if passed else 'FAIL', 'alias': alias, 'launch_id': launch_id,
    'source_commit': commit, 'exit_code': code, 'timed_out': timed_out,
    'termination_confirmed': termination_confirmed, 'forced_cleanup': forced_cleanup,
    'run_directory': str(directory), 'node_rank': node_rank, 'case': prepared['case'],
    'ranks': ranks, 'node_completion_present': complete_file.exists(), 'formal_benchmark': False}
if not passed:
    errors = []
    for file in [log_path] + [output / f'launcher_rank_{rank}.log'
                             for rank in range(node_rank * 8, (node_rank + 1) * 8)]:
        if file.exists():
            selected = [line[:500] for line in file.read_text(errors='replace').splitlines()
                        if re.search(r'error|failed|Traceback|not found|timeout|exception', line, re.I)]
            if selected:
                errors.append({'file': file.name, 'lines': selected[-5:]})
    result['errors'] = errors
(node_dir / 'result.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
sys.exit(0 if passed else 1)
