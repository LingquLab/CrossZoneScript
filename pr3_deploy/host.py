"""由PC拼接portable.py后在指定服务器运行；不执行候选程序。"""
import hashlib
import shutil

BASE = Path('/home/c00996840/ai/DeepGEMM-Ascend')


def ancestor_writable(path):
    path = Path(path)
    while not path.exists():
        path = path.parent
    return path.is_dir() and os.access(str(path), os.W_OK | os.X_OK)


def docker_inventory():
    if not shutil.which('docker'):
        return dict(available=False, containers=[])
    result = subprocess.run(['docker', 'ps', '-a', '--filter', 'name=deepep_test', '--format', '{{.Names}}'],
                            capture_output=True, timeout=15)
    if result.returncode:
        return dict(available=True, query_ok=False, containers=[])
    names = result.stdout.decode().splitlines()
    assert len(names) <= 16, 'too_many_matching_containers'
    rows = []
    for name in names:
        result = subprocess.run(['docker', 'inspect', name], capture_output=True, timeout=10)
        assert result.returncode == 0, 'container_inspect_failed'
        item = json.loads(result.stdout)[0]
        mounts = []
        for mount in item.get('Mounts', []):
            src = mount.get('Source', '')
            candidate = str(BASE / 'deployments' / ('pr3-' + REVISION[:12]) / 'source')
            relevant = src.startswith('/') and os.path.commonpath([src, candidate]) == src
            if relevant or any(word in src.lower() for word in ('deepgemm', 'tilexr')):
                mounts.append({k: mount.get(k) for k in ('Type', 'Source', 'Destination', 'RW')})
        rows.append(dict(name=name, running=bool(item['State']['Running']), mounts=mounts))
    return dict(available=True, query_ok=True, containers=rows)


def sdk_sources(containers):
    paths = {Path('/home/c00996840/ai/TileXR'), Path('/root/TileXR'), Path('/root/tilexr')}
    parent = Path('/home/c00996840/ai')
    if parent.is_dir():
        paths.update(p for p in parent.iterdir() if 'tilexr' in p.name.lower())
    for container in containers:
        paths.update(Path(m['Source']) for m in container['mounts'] if 'tilexr' in m['Source'].lower())
    assert len(paths) <= 32, 'too_many_sdk_candidates'
    rows = []
    for path in sorted(paths):
        if not path.is_dir():
            continue
        row = dict(path=str(path), source_present=True, head=None, matches_required=False)
        if (path / '.git').exists():
            result = subprocess.run(['git', '-C', str(path), 'rev-parse', 'HEAD'], capture_output=True, timeout=10)
            if result.returncode == 0:
                row['head'] = result.stdout.decode().strip()
                row['matches_required'] = row['head'] == SDK_REVISION
        rows.append(row)
    return rows


def inspect():
    assert BASE.absolute() == BASE.resolve(), 'deployment_root_has_symlink'
    writable = ancestor_writable(BASE / 'deployments')
    assert writable, 'deployment_parent_not_writable'
    log_dir = BASE / 'deployments' / ('pr3-inspect-' + RUN_ID)
    assert log_dir.absolute() == log_dir.resolve(), 'deployment_log_has_symlink'
    log_dir.mkdir(parents=True, exist_ok=False)
    # 实际创建任务独占的回执，验证文件系统可写；不碰既有源码。
    with (log_dir / 'write-check.json').open('x', encoding='utf-8') as proof:
        json.dump(dict(host=HOST, task='pr3-source-deploy-84048d5e3053', npu_tests_run=False), proof)
        proof.flush()
        os.fsync(proof.fileno())
    docker = docker_inventory()
    return dict(host=HOST, ssh='passed', status='passed' if writable else 'failed',
                deployment_root=str(BASE), writable=writable, log_dir=str(log_dir), docker=docker,
                sdk_sources=sdk_sources(docker['containers']), sdk_required=SDK_REVISION,
                npu_tests_run=False)


def container_verify(source, containers, commands):
    rows = []
    reference = hashlib.sha256((source / 'docs/pr3/README.md').read_bytes()).hexdigest()
    for item in containers:
        matches = [m for m in item['mounts'] if m['Type'] == 'bind' and
                   os.path.commonpath([str(source), m['Source']]) == m['Source']]
        if not matches:
            rows.append(dict(name=item['name'], status='mapping_missing'))
            continue
        mount = max(matches, key=lambda m: len(m['Source']))
        visible = str(Path(mount['Destination']) / source.relative_to(mount['Source']))
        row = dict(name=item['name'], host_mount=mount['Source'], container_mount=mount['Destination'],
                   source_path=visible, status='not_running')
        if item['running']:
            # 仅stdlib读文件和Git静态查询；不导入deep_gemm/torch/TileXR。
            script = ("import hashlib,json,pathlib,subprocess; p=pathlib.Path(" + repr(visible) + "); "
                      "q=subprocess.run(['git','-C',str(p),'rev-parse','HEAD'],capture_output=True,timeout=8); "
                      "print(json.dumps({'head':q.stdout.decode().strip(),'git_exit':q.returncode,"
                      "'readme_sha256':hashlib.sha256((p/'docs/pr3/README.md').read_bytes()).hexdigest()}))")
            result = commands.run(['docker', 'exec', item['name'], 'python3', '-B', '-c', script], seconds=15, check=False)
            if result.returncode == 0:
                proof = json.loads(result.stdout)
                row.update(proof)
                row['status'] = 'verified' if proof['head'] == REVISION and proof['git_exit'] == 0 and proof['readme_sha256'] == reference else 'verification_failed'
            else:
                row['status'] = 'static_check_unavailable'
        rows.append(row)
    return rows


def main():
    try:
        if MODE == 'inspect':
            result = inspect()
        elif MODE == 'allocate':
            assert BASE.absolute() == BASE.resolve(), 'deployment_root_has_symlink'
            BASE.mkdir(parents=True, exist_ok=True)
            tasklog = BASE / 'deployments' / ('pr3-logs-' + RUN_ID)
            tasklog.mkdir(parents=True, exist_ok=False)
            commands = Commands(tasklog / 'allocate.log', 90)
            source, reused = choose_candidate(BASE, commands, RUN_ID)
            result = dict(host=HOST, status='passed', source=str(source), reused=reused, log_dir=str(tasklog))
        elif MODE == 'deploy':
            source = Path(ALLOCATION['source'])
            assert os.path.commonpath([str(source), str(BASE / 'deployments')]) == str(BASE / 'deployments')
            assert source.absolute() == source.resolve()
            tasklog = Path(ALLOCATION['log_dir'])
            commands = Commands(tasklog / 'deploy.log', 180)
            if ALLOCATION['reused']:
                proof = verify_source(source, commands)
            else:
                bundles = {key: tasklog / (key + '.bundle') for key in ('main', *PINS)}
                for key, file in bundles.items():
                    assert hashlib.sha256(file.read_bytes()).hexdigest() == BUNDLE_HASHES[key], 'bundle_hash_mismatch'
                proof = populate(source, commands, bundles)
            docker = docker_inventory()
            result = dict(host=HOST, ssh='passed', status='passed', source=str(source),
                          reused=ALLOCATION['reused'], log_dir=str(tasklog), **proof,
                          containers=container_verify(source, docker['containers'], commands),
                          sdk_required=SDK_REVISION, sdk_sources=sdk_sources(docker['containers']), npu_tests_run=False)
            (tasklog / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        else:
            raise AssertionError('unknown_phase')
    except Exception as exc:
        result = dict(host=HOST, status='failed', phase=MODE, error_type=type(exc).__name__,
                      reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_task_local_logs', npu_tests_run=False)
    print(json.dumps(result))
    raise SystemExit(0 if result['status'] == 'passed' else 1)


main()
