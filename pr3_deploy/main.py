"""PR3八机隔离源码部署；各阶段单独EXEC，仅静态核验。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shlex
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import HOSTS, connect
from portable import Commands, PINS, REVISION, SDK_REVISION, choose_candidate, populate, verify_source

PC_BASE = Path('D:/cross_zone/DeepGEMM-Ascend')
TASK = 'pr3-source-deploy-84048d5e3053'
assert HOSTS == ['141.61.94.' + str(n) for n in (99, 103, 107, 111, 139, 143, 147, 151)]


def remote(host, mode, saved, run_id, allocation=None, hashes=None):
    client = None
    try:
        code_dir = Path(__file__).resolve().parent
        constants = dict(HOST=host, MODE=mode, RUN_ID=run_id, ALLOCATION=allocation, BUNDLE_HASHES=hashes)
        source = '\n'.join(k + '=' + repr(v) for k, v in constants.items()) + '\n'
        source += (code_dir / 'portable.py').read_text(encoding='utf-8') + '\n'
        source += (code_dir / 'host.py').read_text(encoding='utf-8')
        client = connect(host)
        client.get_transport().set_keepalive(15)
        if mode == 'deploy' and not allocation['reused']:
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(90)
                for key in ('main', *PINS):
                    sftp.put(str(saved.parent / 'prepare' / (key + '.bundle')),
                             allocation['log_dir'] + '/' + key + '.bundle')
        seconds = 210 if mode == 'deploy' else 160
        stdin, stdout, stderr = client.exec_command(
            'timeout -k 5s ' + str(seconds) + 's python3 -u -B -c ' + shlex.quote(source), timeout=seconds + 15)
        stdin.channel.shutdown_write()
        output = stdout.read()
        error = stderr.read()
        code = stdout.channel.recv_exit_status()
        (saved / (host + '-' + mode + '.stdout.log')).write_bytes(output)
        (saved / (host + '-' + mode + '.stderr.log')).write_bytes(error)
        row = json.loads(output)
        assert row['host'] == host
        row['remote_exit_code'] = code
        if code:
            row['status'] = 'failed'
        return row
    except Exception as exc:
        return dict(host=host, status='failed', phase=mode, error_type=type(exc).__name__,
                    reason='inspect_pc_task_logs', npu_tests_run=False)
    finally:
        if client is not None:
            client.close()


def save(path, value):
    path.write_text(json.dumps(value, indent=2), encoding='utf-8')


def prepare(saved, context):
    assert all(row['status'] == 'passed' and row['writable'] for row in context['inspection']['nodes'])
    commands = Commands(saved / 'prepare.log', 530)
    PC_BASE.mkdir(parents=True, exist_ok=True)
    source, reused = choose_candidate(PC_BASE, commands, context['run_id'])
    # 在首次下载前落盘分配信息；失败后据此检查实际效果，不重放不明操作。
    allocation = dict(source=str(source), reused=reused)
    save(saved / 'allocation.json', allocation)
    proof = verify_source(source, commands) if reused else populate(source, commands)
    bundles, hashes = {}, {}
    for key, root in [('main', source)] + [(name, source / 'third-party' / name) for name in PINS]:
        bundle = saved / (key + '.bundle')
        commands.git(root, 'bundle', 'create', str(bundle), 'HEAD', seconds=90)
        commands.git(root, 'bundle', 'verify', str(bundle), seconds=30)
        bundles[key] = str(bundle)
        hashes[key] = hashlib.sha256(bundle.read_bytes()).hexdigest()
    return dict(status='passed', source=str(source), reused=reused, **proof, bundles=bundles,
                bundle_hashes=hashes, sdk_required=SDK_REVISION, sdk_installed=False,
                download_tls_policy='Git command-local sslVerify=false/proxySSLVerify=false; existing proxy environment inherited',
                npu_tests_run=False)


def main():
    parser = argparse.ArgumentParser(description='PR3八机源码部署；仅静态操作，无设备测试')
    parser.add_argument('--args-file', type=Path, required=True,
                        help='JSON显式指定phase=inspect/prepare/deploy，阶段不自动重试')
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert set(args) == {'phase'} and args['phase'] in ('inspect', 'prepare', 'deploy')
    phase = args['phase']
    root = Path.cwd() / 'run' / TASK
    root.mkdir(parents=True, exist_ok=True)
    context_path = root / 'context.json'
    saved = root / phase
    saved.mkdir(exist_ok=False)
    report = dict(task_id=TASK, phase=phase, revision=REVISION, npu_tests_run=False,
                  log_dir=str(saved), saved_report=str(saved / 'result.json'))
    try:
        if phase == 'inspect':
            assert not context_path.exists(), 'context_exists_inspect_before_retry'
            context = dict(run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8],
                           revision=REVISION, npu_tests_run=False)
            save(context_path, context)
            with ThreadPoolExecutor(max_workers=8) as pool:
                rows = list(pool.map(lambda host: remote(host, 'inspect', saved, context['run_id']), HOSTS))
            pc = dict(base=str(PC_BASE), exists=PC_BASE.exists(), no_symlink=PC_BASE.resolve() == PC_BASE.absolute())
            parent = PC_BASE
            while not parent.exists():
                parent = parent.parent
            pc['writable_ancestor'] = os.access(str(parent), os.W_OK)
            report.update(nodes=rows, pc=pc)
            report['status'] = 'passed' if all(r['status'] == 'passed' for r in rows) and pc['no_symlink'] and pc['writable_ancestor'] else 'failed'
            context['inspection'] = report
        else:
            context = json.loads(context_path.read_text(encoding='utf-8'))
            assert context['revision'] == REVISION
            if phase == 'prepare':
                report['pc'] = prepare(saved, context)
                report['status'] = report['pc']['status']
                context['prepared'] = report['pc']
            else:
                prepared = context['prepared']
                assert prepared['head'] == REVISION and prepared['clean']
                # 上传前再次核对同一PC候选及bundle，避免误用变化后的工作树。
                commands = Commands(saved / 'verify-pc.log', 90)
                verify_source(prepared['source'], commands)
                for key, file in prepared['bundles'].items():
                    assert hashlib.sha256(Path(file).read_bytes()).hexdigest() == prepared['bundle_hashes'][key]
                with ThreadPoolExecutor(max_workers=8) as pool:
                    allocations = list(pool.map(lambda host: remote(host, 'allocate', saved, context['run_id']), HOSTS))
                context['allocations'] = allocations
                save(context_path, context)
                assert all(r['status'] == 'passed' for r in allocations), 'allocation_failed_no_upload_started'
                def deploy(allocation):
                    return remote(allocation['host'], 'deploy', saved, context['run_id'], allocation, prepared['bundle_hashes'])
                with ThreadPoolExecutor(max_workers=8) as pool:
                    nodes = list(pool.map(deploy, allocations))
                report.update(pc_source=prepared['source'], nodes=nodes)
                report['status'] = 'passed' if all(r['status'] == 'passed' for r in nodes) else 'failed'
                report['sdk_required'] = SDK_REVISION
                report['scope'] = 'source_only; EP16 entry; eight-host distribution does not validate EP64'
                context['deployed'] = report
        save(context_path, context)
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__,
                      reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_task_local_logs')
    save(saved / 'result.json', report)
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
