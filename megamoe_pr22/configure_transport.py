"""安装独立的容器转接脚本，保留原始 PR 代码和私钥位置。"""
import json
from pathlib import Path

from common import HOSTS, ROOT, CONTAINER, folder, options, remote


def main():
    assert options() == {}
    saved = folder('transport')
    scripts = {name: Path(__file__).with_name(name + '_wrapper.py').read_text(encoding='utf-8') for name in ('ssh', 'scp')}
    inner = r'''from concurrent.futures import ThreadPoolExecutor
import json, subprocess
from pathlib import Path
root = Path(ROOT)
deployment = root / '.megamoe-runs/deployment'
binary = deployment / 'bin'
binary.mkdir(exist_ok=True)
for name, source in SCRIPTS.items():
    path = binary / name
    path.write_text(source, encoding='utf-8')
    path.chmod(0o700)
environment = deployment / 'env.sh'
environment.write_text('#!/usr/bin/env bash\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexport PATH=' + str(binary) + ':/usr/local/python3.12.16/bin:$PATH\n', encoding='utf-8')
def probe(host):
    import shlex
    command = shlex.join(['bash', '-lc', 'test -f /.dockerenv && test -f ' + ROOT + '/scripts/pull_and_run_megamoe_ep64.sh'])
    p = subprocess.run([str(binary / 'ssh'), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=accept-new', host, command], capture_output=True, timeout=12)
    return dict(host=host, exit_code=p.returncode, target_is_container=p.returncode == 0)
with ThreadPoolExecutor(max_workers=7) as pool:
    workers = list(pool.map(probe, HOSTS[1:]))
print('PR22_TRANSPORT_JSON=' + json.dumps(dict(status='passed' if all(r['target_is_container'] for r in workers) else 'failed', workers=workers, original_pr_code_modified=False, pc_private_key_copied=False)), flush=True)
'''
    import shlex
    outer = r'''import json, subprocess
from pathlib import Path
log = Path(ROOT) / '.git/pr22-transport.log'
with log.open('wb') as handle:
    p = subprocess.run(['docker', 'exec', CONTAINER, 'python3', '-B', '-c', PROGRAM], stdout=handle, stderr=handle, timeout=45)
lines = [line for line in log.read_text(errors='replace').splitlines() if line.startswith('PR22_TRANSPORT_JSON=')]
result = json.loads(lines[-1].split('=', 1)[1]) if lines else dict(status='failed', reason='transport_probe_output_missing')
result.update(docker_exit_code=p.returncode, host_log=str(log), npu_workloads_started=False)
print(json.dumps(result))
'''
    program = '\n'.join(k + '=' + repr(v) for k, v in dict(ROOT=ROOT, HOSTS=HOSTS, SCRIPTS=scripts).items()) + '\n' + inner
    source = '\n'.join(k + '=' + repr(v) for k, v in dict(ROOT=ROOT, CONTAINER=CONTAINER, PROGRAM=program).items()) + '\n' + outer
    report = remote(HOSTS[0], source, saved, 65)
    report['saved_report'] = str(saved / 'result.json')
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    if report.get('status') != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
