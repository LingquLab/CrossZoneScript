"""安装独立的容器转接脚本，保留原始 PR 代码和私钥位置。"""
import json
from pathlib import Path

from common import HOSTS, ROOT, CONTAINER, folder, options, remote


def execute(probe_only=False):
    saved = folder('transport')
    scripts = {name: Path(__file__).with_name(name + '_wrapper.py').read_text(encoding='utf-8') for name in ('ssh', 'scp')}
    inner = r'''from concurrent.futures import ThreadPoolExecutor
import json, subprocess
from pathlib import Path
root = Path(ROOT)
deployment = root / '.megamoe-runs/deployment'
binary = deployment / 'bin'
binary.mkdir(exist_ok=True)
if not PROBE_ONLY:
    for name, source in SCRIPTS.items():
        path = binary / name
        path.write_text(source, encoding='utf-8')
        path.chmod(0o700)
    environment = deployment / 'env.sh'
    environment.write_text('#!/usr/bin/env bash\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexport PATH=' + str(binary) + ':/usr/local/python3.12.16/bin:$PATH\n', encoding='utf-8')
def probe(host):
    import shlex
    try:
        inner_probe = 'import json,os,pathlib; print(json.dumps(dict(namespace=os.readlink("/proc/self/ns/mnt"), source_exists=pathlib.Path(' + repr(ROOT + '/scripts/pull_and_run_megamoe_ep64.sh') + ').is_file(), dockerenv_marker=pathlib.Path("/.dockerenv").is_file())))'
        command = shlex.join(['bash', '-lc', shlex.join(['python3', '-B', '-c', inner_probe])])
        common = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=accept-new', host]
        p = subprocess.run([str(binary / 'ssh'), *common, command], capture_output=True, timeout=15)
        record = dict(host=host, exit_code=p.returncode, target_is_container=False)
        if p.returncode == 0:
            record['worker'] = json.loads(p.stdout.decode().strip().splitlines()[-1])
        else:
            record['stderr_bytes'] = len(p.stderr)
        host_probe = 'import json,os,subprocess; x=json.loads(subprocess.check_output(["docker","inspect","deepep_test_zzy"],timeout=8))[0]; print(json.dumps(dict(namespace=os.readlink("/proc/"+str(x["State"]["Pid"])+"/ns/mnt"),running=x["State"]["Running"])))'
        p = subprocess.run(['/usr/bin/ssh', *common, shlex.join(['python3', '-B', '-c', host_probe])], capture_output=True, timeout=15)
        record['host_probe_exit_code'] = p.returncode
        if p.returncode == 0:
            record['expected_container'] = json.loads(p.stdout.decode().strip().splitlines()[-1])
        worker = record.get('worker', {})
        expected = record.get('expected_container', {})
        record['target_is_container'] = bool(worker.get('source_exists') and expected.get('running') and worker.get('namespace') == expected.get('namespace'))
        return record
    except Exception as exc:
        return dict(host=host, target_is_container=False, error_type=type(exc).__name__)
with ThreadPoolExecutor(max_workers=7) as pool:
    workers = list(pool.map(probe, HOSTS[1:]))
print('PR22_TRANSPORT_JSON=' + json.dumps(dict(status='passed' if all(r['target_is_container'] for r in workers) else 'failed', workers=workers, original_pr_code_modified=False, pc_private_key_copied=False)), flush=True)
'''
    import shlex
    outer = r'''import json, subprocess
from pathlib import Path
log = Path(ROOT) / '.git/pr22-transport.log'
with log.open('wb') as handle:
    p = subprocess.run(['docker', 'exec', CONTAINER, 'python3', '-B', '-c', PROGRAM], stdout=handle, stderr=handle, timeout=65)
lines = [line for line in log.read_text(errors='replace').splitlines() if line.startswith('PR22_TRANSPORT_JSON=')]
result = json.loads(lines[-1].split('=', 1)[1]) if lines else dict(status='failed', reason='transport_probe_output_missing')
result.update(docker_exit_code=p.returncode, host_log=str(log), npu_workloads_started=False)
print(json.dumps(result))
'''
    program = '\n'.join(k + '=' + repr(v) for k, v in dict(ROOT=ROOT, HOSTS=HOSTS, SCRIPTS=scripts, PROBE_ONLY=probe_only).items()) + '\n' + inner
    source = '\n'.join(k + '=' + repr(v) for k, v in dict(ROOT=ROOT, CONTAINER=CONTAINER, PROGRAM=program).items()) + '\n' + outer
    report = remote(HOSTS[0], source, saved, 85)
    report['saved_report'] = str(saved / 'result.json')
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def main():
    args = options()
    assert set(args) <= {'probe_only'}
    assert type(args.get('probe_only', False)) is bool
    report = execute(args.get('probe_only', False))
    print(json.dumps(report))
    if report.get('status') != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
