"""安装固定 Git bundle，采集当前容器启动配置，不执行候选代码。"""
import json
from pathlib import Path
import subprocess

root = Path(ROOT)
result = dict(host=HOST, status='failed', stage='populate_host_checkout', host_source_deployed=False)
try:
    assert (root / '.git/crosszone-session').read_text().strip() == SESSION
    log = root / '.git/pr22-deploy.log'
    def run(argv, timeout=60):
        with log.open('ab') as f:
            subprocess.run(argv, stdout=f, stderr=f, check=True, timeout=timeout)
    def output(argv):
        return subprocess.check_output(argv, text=True, timeout=15).strip()
    existing = subprocess.run(['git', '-C', ROOT, 'rev-parse', '--verify', 'HEAD'], capture_output=True, timeout=15)
    if existing.returncode == 0:
        assert existing.stdout.decode().strip() == REVISION, 'existing_owned_checkout_revision_changed'
        assert not output(['git', '-C', ROOT, 'status', '--porcelain']), 'existing_owned_checkout_dirty'
    else:
        run(['git', '-C', ROOT, 'fetch', str(root / '.git/pr22-candidate.bundle'), 'validation/pr22-' + REVISION[:12]])
        run(['git', '-C', ROOT, 'checkout', '-b', 'validation/pr22-' + REVISION[:12], REVISION])
        run(['git', '-C', ROOT, 'remote', 'add', 'origin', URL])
    branch = 'validation/pr22-' + REVISION[:12]
    run(['git', '-C', ROOT, 'config', 'branch.' + branch + '.remote', '.'])
    run(['git', '-C', ROOT, 'config', 'branch.' + branch + '.merge', 'refs/heads/' + branch])
    for name, pin in SUBMODULE_PINS.items():
        child = root / 'third-party' / name
        if not (child / '.git').exists():
            child.mkdir(parents=True, exist_ok=True)
            assert not list(child.iterdir()), 'submodule_directory_not_empty'
            run(['git', 'init', str(child)])
            run(['git', '-C', str(child), 'fetch', str(root / ('.git/pr22-' + name + '.bundle')), 'HEAD'])
            run(['git', '-C', str(child), 'checkout', '--detach', pin])
        assert output(['git', '-C', str(child), 'rev-parse', 'HEAD']) == pin, 'submodule_revision_mismatch'
    assert output(['git', '-C', ROOT, 'rev-parse', 'HEAD']) == REVISION
    assert not output(['git', '-C', ROOT, 'status', '--porcelain']), 'host_checkout_not_clean'
    result.update(status='passed', stage='host_source_ready', host_source_deployed=True, source_clean=True, revision=REVISION)
except Exception as exc:
    result['error_type'] = type(exc).__name__
    result['reason'] = str(exc)[:180] if isinstance(exc, AssertionError) else 'read_host_git_deploy_log'

try:
    p = subprocess.run(['docker', 'inspect', CONTAINER], capture_output=True, timeout=15)
    if p.returncode == 0:
        info = json.loads(p.stdout)[0]
        state = info['State']
        result['container_state'] = {key: state.get(key) for key in ('Status', 'Running', 'ExitCode', 'OOMKilled', 'StartedAt', 'FinishedAt')}
        # 只报告启动 argv；不读取环境变量、日志正文或服务响应。
        result['container_startup'] = dict(command=info['Config'].get('Cmd'), entrypoint=info['Config'].get('Entrypoint'))
except Exception as exc:
    result['container_inspect_error'] = type(exc).__name__
print(json.dumps(result))
