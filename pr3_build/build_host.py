"""仅在已运行的目标容器中建立独立源码和构建目录。"""
import json
from pathlib import Path
import subprocess

source = Path('/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-84048d5e3053/source')
logs = source.parent.parent / ('pr3-build-host-' + RUN_ID)
if globals().get('OFFLINE_HASHES'):
    assert json.loads((logs / 'owner.json').read_text()) == {'task': 'pr3-container-build-84048d5e3053', 'run_id': RUN_ID}
else:
    logs.mkdir(exist_ok=False)
report = dict(host=HOST, npu_tests_run=False, log_dir=str(logs), containers=[])


def run(name, argv, timeout=30, data=None):
    p = subprocess.run(argv, input=data, capture_output=True, timeout=timeout)
    (logs / (name + '.stdout.log')).write_bytes(p.stdout)
    (logs / (name + '.stderr.log')).write_bytes(p.stderr)
    assert p.returncode == 0, name + '_failed'
    return p.stdout


try:
    # 仅记录可见的现有锁及资格记录位置，不取得锁、不释放锁、不运行HCCL。
    lock_query = subprocess.run(['lslocks', '--json', '--output', 'PID,COMMAND,PATH'], capture_output=True, timeout=10)
    if lock_query.returncode == 0:
        locks = json.loads(lock_query.stdout).get('locks', [])
        report['visible_related_locks'] = [row for row in locks if any(word in str(row.get('path', '')).lower()
            for word in ('npu', 'deepgemm', 'tilexr', 'megamoe'))][:32]
    qualification_roots = [Path('/home/c00996840/ai/DeepGEMM-Ascend-public/.megamoe-runs'),
                           Path('/opt/deepgemm-ep64')]
    records = []
    for parent in qualification_roots:
        for pattern in ('*hccl*', '*/*hccl*', '*/*/*hccl*', '*qualification*', '*/*qualification*'):
            for file in parent.glob(pattern):
                if len(records) < 24:
                    records.append(dict(path=str(file), is_file=file.is_file()))
    report['hccl_record_candidates'] = records
    report['hccl_qualification_verified'] = False
    assert run('source-head', ['git', '-C', str(source), 'rev-parse', 'HEAD']).decode().strip() == REVISION
    assert not run('source-clean', ['git', '-C', str(source), 'status', '--porcelain', '--ignore-submodules=none']).strip()
    for name, pin in PINS.items():
        assert run('pin-' + name, ['git', '-C', str(source / 'third-party' / name), 'rev-parse', 'HEAD']).decode().strip() == pin
    names = run('containers', ['docker', 'ps', '-a', '--filter', 'name=deepep_test', '--format', '{{.Names}}']).decode().splitlines()
    assert len(names) <= 16
    for name in names:
        assert name.startswith('deepep_test')
        inspected = json.loads(run('inspect-' + name, ['docker', 'inspect', name]))[0]
        if not inspected['State']['Running']:
            report['containers'].append(dict(name=name, status='skipped_stopped'))
            continue
        resume_stage = globals().get('RESUME_STAGE') if name == 'deepep_test_zzy' else None
        stage = resume_stage or str(source.parent.parent / ('pr3-build-' + RUN_ID + '-' + HOST.rsplit('.', 1)[1] + '-' + name))
        if resume_stage:
            # 只允许此前依赖阶段失败、没有活动任务的本任务目录续作。
            inspect = ("import json,os,pathlib; p=pathlib.Path(" + repr(stage) + "); "
                "assert p.absolute()==p.resolve(); o=json.loads((p/'owner.json').read_text()); "
                "assert o['task']=='pr3-container-build-84048d5e3053'; r=json.loads((p/'result.json').read_text()); "
                "assert r['status']=='failed' and r['phase']=='isolated_dependencies'; "
                "assert not (p/'work').exists()\n"
                "active=[]\n"
                "for q in pathlib.Path('/proc').iterdir():\n"
                " if not q.name.isdigit() or int(q.name)==os.getpid(): continue\n"
                " try: raw=(q/'cmdline').read_bytes(); args=raw.split(b'\\0'); exe=pathlib.Path(os.fsdecode(args[0])).name\n"
                " except OSError: continue\n"
                " if str(p).encode() in raw and (args[0].startswith(str(p/'venv').encode()) or exe in "
                "('g++','cc1plus','ninja','aarch64-target-linux-gnu-g++')): active.append(q.name)\n"
                "assert not active, 'prior_task_process_still_present'\n")
            run('inspect-resume-' + name, ['docker', 'exec', name, 'python3', '-B', '-c', inspect])
        else:
            allocate = ("import json,pathlib; p=pathlib.Path(" + repr(stage) + "); "
                        "assert p.absolute()==p.resolve(); p.mkdir(parents=True,exist_ok=False); "
                        "(p/'owner.json').write_text(json.dumps({'task':'pr3-container-build-84048d5e3053','npu_tests_run':False}))")
            run('allocate-' + name, ['docker', 'exec', name, 'python3', '-B', '-c', allocate])
            run('copy-' + name, ['docker', 'cp', str(source), name + ':' + stage + '/source'], timeout=120)
        offline = stage + '/offline-wheels-' + RUN_ID if globals().get('OFFLINE_HASHES') else None
        if offline:
            run('offline-wheels-' + name, ['docker', 'cp', str(logs / 'wheelhouse'), name + ':' + offline], timeout=30)
        values = dict(STAGE=stage, REVISION=REVISION, PINS=PINS, RESUME=bool(resume_stage), ATTEMPT=RUN_ID,
                      OFFLINE_DIR=offline, OFFLINE_HASHES=globals().get('OFFLINE_HASHES', {}))
        program = '\n'.join(k + '=' + repr(v) for k, v in values.items()) + '\n' + INNER
        output = run('build-' + name, ['timeout', '-k', '15s', '920s', 'docker', 'exec', '-i', name,
                     '/usr/local/python3.12.16/bin/python3', '-B', '-'], timeout=940, data=program.encode())
        lines = [line for line in output.decode(errors='replace').splitlines() if line.startswith('PR3_BUILD_JSON=')]
        assert lines, 'container_result_missing'
        row = json.loads(lines[-1].split('=', 1)[1])
        row['name'] = name
        report['containers'].append(row)
        assert row['status'] == 'passed', 'container_build_incomplete'
    active = [r for r in report['containers'] if r['status'] != 'skipped_stopped']
    report['status'] = 'passed' if active and all(r['status'] == 'passed' for r in active) else 'failed'
except Exception as exc:
    report.update(status='failed', error_type=type(exc).__name__,
                  reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_host_logs')
    # 内层编译失败时仍提取已保存结构化回执，不重放构建。
    for file in logs.glob('build-*.stdout.log'):
        for line in file.read_text(errors='replace').splitlines():
            if line.startswith('PR3_BUILD_JSON='):
                row = json.loads(line.split('=', 1)[1])
                row['name'] = file.name[len('build-'):-len('.stdout.log')]
                if not any(r.get('name') == row['name'] for r in report['containers']):
                    report['containers'].append(row)
(logs / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'passed' else 1)
