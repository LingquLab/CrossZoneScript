"""固定 exp PR #1 及构建子模块；日志仅保留在绿区。"""
import json
import os
from pathlib import Path
import subprocess

COMMIT = '1f4270483ebff5553207bbd819223aee625cec85'
ORIGIN = 'https://gitcode.com/Yancy_/exp.git'
SUBMODULES = {
    'third-party/deep-jit': '18fe520b0473fc45d32d2f0e86923da707de19ab',
    'third-party/magic_enum': 'b233b96e49d371bad00300f59b5ba581100b8745',
}


def prepare(target, log_path):
    target, log_path = Path(target), Path(log_path)
    stage = 'check_target'
    report = dict(target=str(target), status='failed', stage=stage, npu_tests_run=False)
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', GIT_LFS_SKIP_SMUDGE='1')
    git = ['git', '-c', 'http.proxy=http://141.1.209.5:9999', '-c', 'http.sslVerify=false',
           '-c', 'core.autocrlf=false', '-c', 'filter.lfs.required=false',
           '-c', 'filter.lfs.process=', '-c', 'filter.lfs.smudge=']
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open('wb') as log:
        def run(args, cwd=target, timeout=150):
            p = subprocess.run(list(map(str, args)), cwd=cwd, env=env, stdout=subprocess.PIPE,
                               stderr=log, timeout=timeout)
            log.write(p.stdout)
            log.flush()
            assert p.returncode == 0, 'command_exit_' + str(p.returncode)
            return p.stdout.decode('utf-8').strip()
        try:
            assert not target.is_symlink(), 'symlink_target'
            if target.exists():
                assert (target / '.git').is_dir(), 'existing_target_not_checkout'
                assert run(git + ['remote', 'get-url', 'origin']) == ORIGIN, 'origin_mismatch'
                assert run(git + ['rev-parse', 'HEAD']) == COMMIT, 'existing_revision_mismatch'
                assert not run(git + ['status', '--porcelain']), 'existing_worktree_dirty'
                report['reused_checkout'] = True
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                stage = 'clone'
                run(git + ['clone', '--no-checkout', '--filter=blob:none', ORIGIN, str(target)],
                    cwd=target.parent, timeout=180)
                stage = 'fetch_pr'
                run(git + ['fetch', '--depth=1', 'origin', 'refs/merge-requests/1/head'])
                assert run(git + ['rev-parse', 'FETCH_HEAD']) == COMMIT, 'pr_head_changed'
                run(git + ['checkout', '--detach', COMMIT])
                report['reused_checkout'] = False
            stage = 'submodules'
            # 仅初始化编译所需的两个子模块，不拉取 IDE 子模块。
            run(git + ['submodule', 'update', '--init', '--depth=1', *SUBMODULES], timeout=240)
            for relative, revision in SUBMODULES.items():
                assert run(git + ['rev-parse', 'HEAD'], target / relative) == revision, 'submodule_revision_mismatch'
                assert not run(git + ['status', '--porcelain'], target / relative), 'submodule_dirty'
            assert not run(git + ['status', '--porcelain']), 'source_dirty_after_clone'
            stage = 'local_excludes'
            exclude = target / '.git/info/exclude'
            previous = exclude.read_text(encoding='utf-8') if exclude.exists() else ''
            exclude.write_text(previous + '\n/run/\n/.exp-validation/\n', encoding='utf-8')
            stage = 'dependency_paths'
            if os.name != 'nt':
                paths = {
                    'python': '/home/anaconda3/envs/arc-vexa/bin/python',
                    'cann': '/home/Ascend/cann-9.2.0',
                    'hcomm': '/home/Ascend/cann-9.2.0/lib64/libhcomm.so',
                    'compiler': '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13/bin/aarch64-conda-linux-gnu-c++',
                }
                report['dependency_paths_present'] = {k: Path(v).exists() for k, v in paths.items()}
                assert all(report['dependency_paths_present'].values()), 'missing_preexisting_dependency'
            report.update(status='passed', stage='completed', commit=COMMIT,
                          submodules=SUBMODULES, source_clean=True,
                          download_tls='command_local_skip_verification', log=str(log_path))
        except Exception as exc:
            report.update(stage=stage, error_type=type(exc).__name__, reason=str(exc)[:180], log=str(log_path))
    return report


if __name__ == '__main__':
    result = prepare('/home/c00996840/ai/exp', '/home/c00996840/ai/exp-clone-pr1.log')
    if result['status'] == 'passed':
        root = Path(result['target'])
        folder = root / 'run/scripts'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'clone-pr1.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    raise SystemExit(0 if result['status'] == 'passed' else 1)
