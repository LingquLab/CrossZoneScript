"""为固定 TileXR 对比提交创建隔离副本、核验既有后端并构建 Host 时钟扩展。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
CANN = Path('/home/c00996840/pkg/cann-9.3.0')
PYTHON = Path('/home/anaconda3/envs/arc-vexa/bin/python')
TOOLCHAIN = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
ORIGIN = 'https://gitcode.com/chaowick/exp.git'
BRANCH = 'codex/deepgemm-ascend-tilexr-clock-compare'
BACKEND_REVISION = 'f5ea3045ba7f5c181b10f804f1eabd572db7b431'
BACKEND_SHA256 = '7d06b6240eca432f52ac3a4a6c345e7ab762d4d7de7a36b0710b70f53097d748'
SUBMODULES = ('third-party/deep-jit', 'third-party/magic_enum')


def validate_options(options):
    assert isinstance(options, dict) and set(options) == {'action', 'commit'}, 'invalid_prepare_fields'
    assert options['action'] in ('prepare', 'repair-prepare-clone'), 'invalid_prepare_action'
    assert isinstance(options['commit'], str) and re.fullmatch(r'[0-9a-f]{40}', options['commit']), 'invalid_commit'
    return options['commit']


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(options):
    commit = validate_options(options)
    base = ROOT / '.exp-validation' / ('tilexr-' + commit[:12])
    receipt = base / 'prepare-result.json'
    recovered_from = None
    if options['action'] == 'repair-prepare-clone' and receipt.is_file():
        prior = json.loads(receipt.read_text(encoding='utf-8'))
        assert prior.get('commit') == commit, 'recovery_commit_mismatch'
        if prior.get('status') != 'passed':
            assert prior.get('status') == 'failed' and prior.get('stage') == 'clone_candidate', 'unexpected_recovery_stage'
            assert not (base / 'clock').exists(), 'build_effects_require_separate_inspection'
            assert not base.is_symlink() and base.resolve().parent == (ROOT / '.exp-validation').resolve()
            for directory in Path('/proc').iterdir():
                if not directory.name.isdecimal():
                    continue
                try:
                    command = (directory / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                except FileNotFoundError:
                    continue
                assert str(base) not in command, 'candidate_process_still_present_no_recovery'
            archived = base.with_name(base.name + '-failed-clone-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
            assert not archived.exists() and archived.parent.resolve() == base.parent.resolve()
            base.rename(archived)
            recovered_from = str(archived)
    report = dict(status='failed', phase='tilexr_compare_prepare', commit=commit,
                  source_origin=ORIGIN, source_branch=BRANCH, candidate_root=str(base),
                  cann_root=str(CANN), npu_tests_run=False, device_jit_validated=False,
                  full_package_built=False, backend_rebuilt=False, blue_hosts_used=False,
                  scope='isolated_source_and_host_extension_only')
    if recovered_from:
        report['preserved_failed_candidate'] = recovered_from
        report['recovery_change'] = 'fetch_fixed_candidate_from_public_remote_instead_of_local_clone'
    if base.exists():
        if base.is_symlink() or not receipt.is_file():
            report['reason'] = 'prior_prepare_effects_unconfirmed_no_replay'
            return report
        saved = json.loads(receipt.read_text(encoding='utf-8'))
        assert saved.get('commit') == commit, 'existing_prepare_commit_mismatch'
        if saved.get('status') == 'passed':
            manifest = json.loads((base / 'clock/manifest.json').read_text(encoding='utf-8'))
            binaries = list((base / 'clock/site/exp_clock_pr1').glob('_C.*.so'))
            assert len(binaries) == 1 and digest(binaries[0]) == manifest['binary_sha256'] == saved['clock_binary_sha256']
            report.update(saved, read_only=True, reused_saved_result=True,
                          evidence_origin='saved_prepare_receipt_with_current_clock_binary_hash')
        else:
            report.update(reason='prior_prepare_not_passed_no_replay', prior_status=saved.get('status'),
                          prior_stage=saved.get('stage'), read_only=True)
        return report

    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    folder = ROOT / 'run/scripts' / ('tilexr-prepare-' + commit[:12])
    folder.mkdir(parents=True, exist_ok=True)
    log_path = folder / ('prepare_' + stamp + '.log')
    final_path = folder / 'prepare_final.log'
    report.update(log=str(log_path), final_log=str(final_path), stage='verify_prerequisites')
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', GIT_LFS_SKIP_SMUDGE='1')
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    git = ['git', '-c', 'core.autocrlf=false', '-c', 'filter.lfs.required=false',
           '-c', 'filter.lfs.process=', '-c', 'filter.lfs.smudge=']
    network_git = git + ['-c', 'http.proxy=http://141.1.209.5:9999', '-c', 'http.sslVerify=false']
    process = None
    claimed = False

    def checkpoint():
        if claimed:
            receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')

    def interrupted(signum, frame):
        raise InterruptedError('prepare_signal_' + str(signum))

    old_handlers = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM)}
    with log_path.open('xb') as log, final_path.open('wb') as final:
        def run(argv, cwd=ROOT, timeout=120):
            nonlocal process
            process = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                output, _ = process.communicate(timeout=timeout)
            finally:
                if process.poll() is None:
                    report['owned_process_terminated'] = True
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        output, _ = process.communicate(timeout=30)
                    except subprocess.TimeoutExpired:
                        report['forced_kill'] = True
                        os.killpg(process.pid, signal.SIGKILL)
                        output, _ = process.communicate(timeout=10)
                    log.write(output or b'')
                    final.write(output or b'')
                    log.flush()
                    final.flush()
            log.write(output or b'')
            final.write(output or b'')
            log.flush()
            final.flush()
            assert process.returncode == 0, 'command_exit_' + str(process.returncode)
            return output.decode('utf-8').strip()

        try:
            assert ROOT.is_dir() and not base.is_symlink()
            assert all(path.is_file() for path in (CANN / 'set_env.sh', PYTHON,
                TOOLCHAIN / 'bin/aarch64-conda-linux-gnu-c++')), 'missing_preexisting_dependency'
            source_status = run(git + ['status', '--porcelain'])
            assert not source_status, 'original_exp_checkout_dirty'
            original_commit = run(git + ['rev-parse', 'HEAD'])
            report['original_exp_commit'] = original_commit
            backend = ROOT / '.exp-validation/dispatch-backend-weekly93'
            backend_manifest = json.loads((backend / 'manifest.json').read_text(encoding='utf-8'))
            native = list((backend / 'site/deep_ep').glob('_C.*.so'))
            assert backend_manifest['status'] == 'passed' and backend_manifest['backend_revision'] == BACKEND_REVISION
            assert backend_manifest['cann_root'] == str(CANN), 'backend_cann_root_mismatch'
            assert len(native) == 1 and digest(native[0]) == backend_manifest['binary_sha256'] == BACKEND_SHA256
            report.update(backend_binary_sha256=BACKEND_SHA256, backend_revision=BACKEND_REVISION,
                          backend_site=str(backend / 'site'))
            base.mkdir(parents=True, exist_ok=False)
            claimed = True
            report.update(status='running', stage='clone_candidate')
            checkpoint()
            source = base / 'source'
            source.mkdir()
            run(git + ['init', source])
            run(git + ['remote', 'add', 'origin', ORIGIN], cwd=source)
            report['stage'] = 'fetch_fixed_candidate'
            checkpoint()
            run(network_git + ['fetch', '--depth=1', '--no-tags', 'origin', commit], cwd=source, timeout=180)
            assert run(git + ['rev-parse', 'FETCH_HEAD'], cwd=source) == commit, 'fetched_commit_mismatch'
            assert run(git + ['cat-file', '-t', commit], cwd=source) == 'commit'
            run(git + ['merge-base', '--is-ancestor', commit, 'FETCH_HEAD'], cwd=source)
            run(git + ['checkout', '--detach', commit], cwd=source)
            assert run(git + ['rev-parse', 'HEAD'], cwd=source) == commit
            report.update(stage='clone_fixed_local_submodules', submodules={})
            checkpoint()
            for relative in SUBMODULES:
                row = run(git + ['ls-tree', commit, '--', relative], cwd=source).split()
                assert len(row) == 4 and row[:2] == ['160000', 'commit'], 'invalid_submodule_gitlink'
                revision = row[2]
                dependency = source / relative
                dependency.mkdir(exist_ok=True)
                run(git + ['init', dependency])
                url = run(git + ['config', '-f', '.gitmodules', '--get', 'submodule.' + relative + '.url'], cwd=source)
                assert url in ('https://github.com/deepseek-ai/DeepJIT.git', 'https://github.com/Neargye/magic_enum.git')
                run(git + ['remote', 'add', 'origin', url], cwd=dependency)
                run(network_git + ['fetch', '--depth=1', '--no-tags', 'origin', revision], cwd=dependency, timeout=180)
                run(git + ['checkout', '--detach', revision], cwd=source / relative)
                assert run(git + ['rev-parse', 'HEAD'], cwd=source / relative) == revision
                report['submodules'][relative] = revision
            assert not run(git + ['status', '--porcelain'], cwd=source), 'candidate_source_dirty'
            report.update(stage='build_host_extension', source=str(source), source_clean=True,
                          candidate_source_files_sha256={name: digest(source / name) for name in
                            ('scripts/clock_ab/build.py', 'scripts/clock_ab/clock_binding.cpp',
                             'deep_gemm/include/deep_gemm/tilexr_clock_align.hpp',
                             'deep_gemm/mega/tilexr_clock_align.py')},
                          download_tls='command_local_skip_verification_for_gitcode_fetch')
            checkpoint()
            run([PYTHON, '-B', source / 'scripts/clock_ab/build.py', 'clock', '--cann-root', CANN,
                 '--output', base / 'clock', '--toolchain-root', TOOLCHAIN], cwd=source, timeout=1100)
            clock_manifest = json.loads((base / 'clock/manifest.json').read_text(encoding='utf-8'))
            clock_binaries = list((base / 'clock/site/exp_clock_pr1').glob('_C.*.so'))
            assert clock_manifest['status'] == 'passed' and clock_manifest['commit'] == commit
            assert clock_manifest['cann_root'] == str(CANN) and clock_manifest['npu_tests_run'] is False
            assert len(clock_binaries) == 1 and digest(clock_binaries[0]) == clock_manifest['binary_sha256']
            assert run(git + ['rev-parse', 'HEAD']) == original_commit and not run(git + ['status', '--porcelain'])
            assert not run(git + ['status', '--porcelain'], cwd=source)
            report.update(status='passed', stage='completed', clock_binary_sha256=clock_manifest['binary_sha256'],
                          clock_site=str(base / 'clock/site'), original_exp_checkout_modified=False)
        except BaseException as exc:
            report.update(status='failed', error_type=type(exc).__name__,
                reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_saved_prepare_log')
        finally:
            checkpoint()
            for sig, previous in old_handlers.items():
                signal.signal(sig, previous)
    if report['status'] != 'passed':
        lines = [line[:240] for line in log_path.read_text(errors='replace').splitlines()
                 if re.search(r'error:|fatal:|undefined reference|ImportError|ModuleNotFoundError|AssertionError', line)
                 and not re.search(r'password|secret|Authorization|PRIVATE KEY|token', line, re.I)]
        report['error_excerpt'] = list(dict.fromkeys(lines[-3:]))
        checkpoint()
    return report


def main():
    result = prepare(globals().get('OPTIONS'))
    print(json.dumps(result))
    raise SystemExit(0 if result['status'] == 'passed' else 1)


if __name__ == '__main__':
    main()
