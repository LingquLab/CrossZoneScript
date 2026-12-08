"""将 PC 已验证的 Git 源码及子模块离线分发到八机约定目录。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess

from common import CONTAINER, HOSTS, REVISION, ROOT, URL, connect, folder, options, remote

SESSION = 'a62386d1-870f-4734-b7ad-a81765483713'

INITIALIZE = r'''
import json, subprocess
from pathlib import Path
root = Path(ROOT)
result = dict(status='failed', host=HOST, stage='initialize_host_checkout')
try:
    if root.exists():
        assert (root / '.git/crosszone-session').is_file(), 'existing_deployment_not_owned_by_session'
        assert (root / '.git/crosszone-session').read_text().strip() == SESSION, 'deployment_owner_mismatch'
    else:
        root.mkdir(parents=True, exist_ok=False)
        p = subprocess.run(['git', 'init', str(root)], capture_output=True, timeout=20)
        assert p.returncode == 0, 'git_init_failed'
        (root / '.git/crosszone-session').write_text(SESSION + '\n')
    result['status'] = 'passed'
except Exception as exc:
    result['error_type'] = type(exc).__name__
    result['reason'] = str(exc)[:180] if isinstance(exc, AssertionError) else 'initialization_failed'
print(json.dumps(result))
'''


def prefix(host):
    values = dict(HOST=host, ROOT=ROOT, CONTAINER=CONTAINER, REVISION=REVISION, URL=URL, SESSION=SESSION)
    return '\n'.join(k + '=' + repr(v) for k, v in values.items()) + '\n'


def main():
    assert options() == {}
    saved = folder('deploy-hosts')
    previous = sorted((Path.cwd() / 'run/pr22').glob('prepare-*/result.json'))[-1]
    prepared = json.loads(previous.read_text(encoding='utf-8'))
    assert prepared['pc']['status'] == 'passed' and prepared['pc']['head'] == REVISION
    pc_root = Path('D:/cross_zone/DeepGEMM-Ascend-public')
    bundles = {'candidate.bundle': Path(prepared['pc']['bundle'])}
    submodule_pins = {}
    for name in ('deep-jit', 'magic_enum'):
        sub = pc_root / 'third-party' / name
        pin = subprocess.check_output(['git', '-C', str(sub), 'rev-parse', 'HEAD'], text=True, timeout=15).strip()
        expected = subprocess.check_output(['git', '-C', str(pc_root), 'rev-parse', REVISION + ':third-party/' + name], text=True, timeout=15).strip()
        assert pin == expected, 'pc_submodule_pin_mismatch'
        bundle = saved / (name + '.bundle')
        with (saved / (name + '.bundle.log')).open('wb') as log:
            subprocess.run(['git', '-C', str(sub), 'bundle', 'create', str(bundle), '--all'], stdout=log, stderr=log, timeout=120, check=True)
        bundles[name + '.bundle'] = bundle
        submodule_pins[name] = pin
    deploy_code = Path(__file__).with_name('deploy_host_remote.py').read_text(encoding='utf-8')

    def deploy(host):
        initialized = remote(host, prefix(host) + INITIALIZE, saved, 35)
        if initialized.get('status') != 'passed':
            return initialized
        client = None
        try:
            client = connect(host)
            with client.open_sftp() as sftp:
                for name, local in bundles.items():
                    target = ROOT + '/.git/pr22-' + name
                    sftp.put(str(local), target)
            client.close()
            client = None
            source = prefix(host) + 'SUBMODULE_PINS=' + repr(submodule_pins) + '\n' + deploy_code
            return remote(host, source, saved, 120)
        except Exception as exc:
            return dict(host=host, status='failed', stage='upload_git_bundles', error_type=type(exc).__name__)
        finally:
            if client is not None: client.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(deploy, HOSTS))
    report = dict(phase='deploy_host_sources', revision=REVISION, nodes=nodes,
        previous_container_environment=prepared['nodes'],
        containers_synchronized=False, npu_workloads_started=False,
        saved_report=str(saved / 'result.json'))
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    if not all(row.get('status') == 'passed' for row in nodes):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
