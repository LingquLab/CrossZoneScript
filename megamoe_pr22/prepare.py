"""准备绿区 PC 固定源码，并修复环境探针；不启动 NPU 工作负载。"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess

from common import BRANCH, CONTAINER, HOSTS, REVISION, ROOT, URL, folder, options, remote


def prepare_pc(saved):
    root = Path('D:/cross_zone/DeepGEMM-Ascend-public')
    report = dict(path=str(root), status='failed', revision=REVISION)
    log_path = saved / 'pc-clone.log'
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    try:
        def run(argv, timeout=240):
            with log_path.open('ab') as log:
                subprocess.run(argv, stdout=log, stderr=log, timeout=timeout, env=env, check=True)

        if not root.exists():
            root.parent.mkdir(parents=True, exist_ok=True)
            run(['git', 'clone', '--filter=blob:none', '--single-branch', '--branch', BRANCH, URL, str(root)])
        assert (root / '.git').is_dir(), 'existing_directory_is_not_checkout'
        origin = subprocess.check_output(['git', '-C', str(root), 'remote', 'get-url', 'origin'], env=env, timeout=15, text=True).strip()
        assert origin == URL, 'unexpected_existing_origin'
        dirty = subprocess.check_output(['git', '-C', str(root), 'status', '--porcelain'], env=env, timeout=30)
        assert not dirty.strip(), 'existing_checkout_dirty'
        run(['git', '-C', str(root), 'fetch', 'origin', REVISION])
        pin_branch = 'validation/pr22-' + REVISION[:12]
        branches = subprocess.check_output(['git', '-C', str(root), 'branch', '--list', pin_branch], env=env, timeout=10, text=True)
        if branches.strip():
            run(['git', '-C', str(root), 'switch', pin_branch])
        else:
            run(['git', '-C', str(root), 'switch', '-c', pin_branch, REVISION])
        actual = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], env=env, timeout=10, text=True).strip()
        assert actual == REVISION, 'candidate_commit_mismatch'
        # 原入口执行 pull --ff-only；本地上游固定为自身，防止测试期间追逐分支。
        run(['git', '-C', str(root), 'config', 'branch.' + pin_branch + '.remote', '.'])
        run(['git', '-C', str(root), 'config', 'branch.' + pin_branch + '.merge', 'refs/heads/' + pin_branch])
        run(['git', '-C', str(root), 'submodule', 'update', '--init', '--', 'third-party/deep-jit', 'third-party/magic_enum'], 300)
        run(['git', '-C', str(root), 'bundle', 'create', str(saved / 'candidate.bundle'), pin_branch], 180)
        report.update(status='passed', head=actual, source_clean=True, bundle=str(saved / 'candidate.bundle'))
    except Exception as exc:
        report['error_type'] = type(exc).__name__
        report['reason'] = str(exc)[:160] if isinstance(exc, AssertionError) else 'read_local_saved_log'
    report['log'] = str(log_path)
    return report


def main():
    assert options() == {}
    saved = folder('prepare')
    code = Path(__file__).with_name('prepare_environment_remote.py').read_text(encoding='utf-8')

    def inspect(host):
        constants = dict(HOST=host, ROOT=ROOT, CONTAINER=CONTAINER)
        source = '\n'.join(k + '=' + repr(v) for k, v in constants.items()) + '\n' + code
        return remote(host, source, saved, timeout=115)

    with ThreadPoolExecutor(max_workers=9) as pool:
        pc_job = pool.submit(prepare_pc, saved)
        rows = list(pool.map(inspect, HOSTS))
        pc = pc_job.result()
    report = dict(phase='prepare_pc_and_container_environment', pc=pc, nodes=rows,
                  npu_workloads_started=False, saved_report=str(saved / 'result.json'))
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    if pc['status'] != 'passed' or any(row.get('status') != 'passed' for row in rows):
        # 返回细节后使进程失败，不能把 JSON 中的失败当成 EXEC PASS。
        print('prepare_incomplete; inspect saved_report in stdout capture', file=__import__('sys').stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
