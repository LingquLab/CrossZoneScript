"""运行明确选择的 exp 绿区阶段，认证信息只在绿区使用。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ACTIONS = {'focused-build': ('focused_build_remote.py', 1100),
           'focused-resume-env': ('focused_build_remote.py', 1100),
           'focused-resume-math': ('focused_build_remote.py', 1100),
           'focused-build-cxx17': ('focused_build_remote.py', 1350),
           'validate-cxx17-jit': ('validate_cxx17_jit_remote.py', 510),
           'deploy-benchmark': ('deploy_benchmark_remote.py', 1500),
           'deploy-benchmark-cxx17': ('deploy_benchmark_remote.py', 1500),
           'resume-benchmark-cxx17': ('deploy_benchmark_remote.py', 1500),
           'inspect-occupants': ('inspect_occupants_remote.py', 120),
           'inspect-weekly93-occupants': ('inspect_occupants_remote.py', 150),
           'inspect-occupant-identity': ('inspect_occupant_identity_remote.py', 90),
           'inspect-dispatch-prereqs': ('inspect_dispatch_prereqs_remote.py', 120),
           'build-dispatch-backend': ('build_dispatch_backend_remote.py', 1350),
           'resume-dispatch-backend': ('build_dispatch_backend_remote.py', 1350),
           'resume-dispatch-backend-declaration': ('build_dispatch_backend_remote.py', 1350),
           'scan-cann-symbols': ('scan_cann_symbols_remote.py', 300),
           'scan-cann-saved': ('scan_cann_symbols_remote.py', 300),
           'inspect-cann93': ('inspect_cann93_remote.py', 240),
           'inspect-cann93-import': ('inspect_cann93_import_remote.py', 510),
           'build-cann93': ('build_cann93_remote.py', 2700),
           'dispatch-smoke8': ('dispatch_smoke8_remote.py', 1050),
           'dispatch-smoke8-cann93': ('dispatch_smoke8_remote.py', 1320),
           'dispatch-smoke8-cann93-cann92-runtime': ('dispatch_smoke8_remote.py', 1320),
           'dispatch-smoke8-hybrid-preload': ('dispatch_smoke8_remote.py', 1440),
           'resume-smoke8-hybrid-preload': ('dispatch_smoke8_remote.py', 1440),
           'dispatch-smoke8-hybrid-toolkit': ('dispatch_smoke8_remote.py', 1440),
           'inspect-smoke8-cann93': ('inspect_cann93_smoke_remote.py', 150),
           'inspect-hybrid-smoke-failure': ('inspect_cann93_smoke_remote.py', 180),
           'inspect-hybrid-toolkit-failure': ('inspect_cann93_smoke_remote.py', 180),
           'prepare-weekly93': ('weekly93_prepare_remote.py', 3300),
           'resume-weekly93-ops': ('weekly93_prepare_remote.py', 3300),
           'install-weekly93-180': ('weekly93_install_remote.py', 3300),
           'rollout-weekly93': ('weekly93_rollout_remote.py', 9000),
           'debug-weekly93': ('weekly93_debug_remote.py', 2700),
           'resume-debug-weekly93': ('weekly93_debug_remote.py', 2700),
           'inspect-aicpu-cann93': ('inspect_cann93_aicpu_remote.py', 180),
           'probe-collective-cann93': ('probe_cann93_collective_remote.py', 900),
           'probe-collective-weekly93': ('probe_cann93_collective_remote.py', 900),
           'inspect-hybrid-loader': ('inspect_hybrid_loader_remote.py', 360),
           'dispatch-ep64': ('dispatch_ep64_remote.py', 1650),
           'dispatch-ep64-weekly93': ('dispatch_ep64_remote.py', 1950),
           'retry-ep64-weekly93': ('dispatch_ep64_remote.py', 2250),
           'probe-ep64-weekly93-collective': ('dispatch_ep64_remote.py', 1500),
           'probe-ep16-weekly93-collective': ('dispatch_ep64_remote.py', 1200),
           'dispatch-ep16-weekly93': ('dispatch_ep64_remote.py', 1200),
           'dispatch-pairs-weekly93': ('dispatch_ep64_remote.py', 5000),
           'retry-pairs-weekly93': ('dispatch_ep64_remote.py', 5000),
           'retry-pair34-weekly93': ('dispatch_ep64_remote.py', 1800),
           'wait-stable-pair34-weekly93': ('dispatch_ep64_remote.py', 2400),
           'continue-wait-pair34-weekly93': ('dispatch_ep64_remote.py', 3300),
           'probe-pair34-ports-weekly93': ('dispatch_ep64_remote.py', 2400),
           'dispatch-four-host-groups-weekly93': ('dispatch_ep64_remote.py', 3800),
           'dispatch-eight-after-four-weekly93': ('dispatch_ep64_remote.py', 2400),
           'validate-completed-ep64-weekly93': ('weekly93_ep64_saved_remote.py', 180),
           'distributions-ep64-weekly93': ('weekly93_ep64_distributions_remote.py', 120),
           'status-pair34-weekly93': ('weekly93_pair34_status_remote.py', 30),
           'inspect-pairs-weekly93': ('weekly93_pairs_inspection_remote.py', 120),
           'inspect-pair34-weekly93': ('weekly93_pair34_failure_remote.py', 120),
           'inspect-pair34-channel-weekly93': ('weekly93_pair34_failure_remote.py', 150),
           'inspect-pair34-ports-weekly93': ('weekly93_pair34_failure_remote.py', 150),
           'recover-ep16-weekly93-collective': ('recover_collective16_remote.py', 180),
           'status-ep64-weekly93': ('weekly93_ep64_status_remote.py', 90),
           'inspect-ep64-weekly93-failure': ('weekly93_failure_remote.py', 210),
           'inspect-weekly93-aicpu-provenance': ('weekly93_failure_remote.py', 210),
           'inspect-weekly93-aicpu-packages': ('weekly93_failure_remote.py', 240),
           'inspect-weekly93-aicpu-loader': ('weekly93_failure_remote.py', 240),
           'inspect-weekly93-package-paths': ('weekly93_package_path_remote.py', 150),
           'inspect-weekly93-package-members': ('weekly93_package_path_remote.py', 180),
           'inspect-jit': ('inspect_jit_remote.py', 90),
           'probe-jit-toolchain': ('probe_jit_toolchain_remote.py', 510),
           'probe-jit-toolchain-env': ('probe_jit_toolchain_remote.py', 510),
           'probe-jit-cxx17': ('probe_jit_toolchain_remote.py', 360),
           'inspect-focused': ('inspect_focused_remote.py', 90)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON；必须显式指定 action，无默认动作')
    parser.add_argument('--action', choices=sorted(ACTIONS), help='执行阶段，无默认动作')
    args = parser.parse_args()
    options = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(options) <= {'action'}
    action = options.get('action', args.action)
    assert action in ACTIONS, 'explicit_action_required'
    filename, timeout = ACTIONS[action]
    retry_pairs = action == 'retry-pairs-weekly93'
    four_host_groups = action == 'dispatch-four-host-groups-weekly93'
    eight_after_four = action == 'dispatch-eight-after-four-weekly93'
    port_range_pair34 = action == 'probe-pair34-ports-weekly93'
    continue_idle_pair34 = action == 'continue-wait-pair34-weekly93'
    stable_pair34 = action in ('wait-stable-pair34-weekly93', 'continue-wait-pair34-weekly93')
    retry_pair34 = action in ('retry-pair34-weekly93', 'wait-stable-pair34-weekly93', 'continue-wait-pair34-weekly93')
    if retry_pairs:
        action = 'dispatch-pairs-weekly93'
    if retry_pair34:
        action = 'dispatch-ep16-weekly93'
    if port_range_pair34:
        action = 'dispatch-ep16-weekly93'
    if four_host_groups:
        action = 'dispatch-ep64-weekly93'
    if eight_after_four:
        action = 'dispatch-ep64-weekly93'
    base = Path.cwd()
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key = next((p for p in (Path(context['private_key_path']).parent / 'npass_id_rsa', base / 'npass_id_rsa',
                           Path.home() / '.ssh/npass_id_rsa', Path.home() / 'npass_id_rsa') if p.is_file()), None)
    assert key is not None
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
    source = Path(__file__).with_name(filename).read_bytes()
    if action in ('validate-completed-ep64-weekly93', 'distributions-ep64-weekly93'):
        scripts = Path(__file__).resolve().parent
        prefix = 'NODE_SOURCE=' + repr((scripts / 'weekly93_ep64_saved_node.py').read_text(encoding='utf-8')) + '\n'
        prefix += 'OCCUPANT_SOURCE=' + repr((scripts / 'inspect_occupants_node.py').read_text(encoding='utf-8')) + '\n'
        prefix += (scripts / 'aggregate_dispatch.py').read_text(encoding='utf-8') + '\n'
        if action == 'distributions-ep64-weekly93':
            prefix += (scripts / 'dispatch_distributions.py').read_text(encoding='utf-8') + '\n'
        source = prefix.encode() + source
    elif action in ('inspect-pairs-weekly93', 'inspect-pair34-weekly93', 'inspect-pair34-channel-weekly93', 'inspect-pair34-ports-weekly93'):
        scripts = Path(__file__).resolve().parent
        prefix = 'NODE_SOURCE=' + repr((scripts / 'weekly93_pairs_inspection_node.py').read_text(encoding='utf-8')) + '\n'
        prefix += 'OCCUPANT_SOURCE=' + repr((scripts / 'inspect_occupants_node.py').read_text(encoding='utf-8')) + '\n'
        source = prefix.encode() + source
        if action in ('inspect-pair34-channel-weekly93', 'inspect-pair34-ports-weekly93'):
            source = b'CHANNEL_FAILURE=True\n' + source
        if action == 'inspect-pair34-ports-weekly93':
            source = b'PORT_DETAILS_ONLY=True\n' + source
    elif action in ('inspect-weekly93-package-paths', 'inspect-weekly93-package-members'):
        node = Path(__file__).with_name('weekly93_package_path_node.py').read_text(encoding='utf-8')
        source = ('NODE_SOURCE=' + repr(node) + '\n').encode() + source
        if action == 'inspect-weekly93-package-members':
            inventory = Path(__file__).with_name('signed_aicpu_inventory.py').read_text(encoding='utf-8')
            source = ('PACKAGE_MEMBERS_ONLY=True\nINVENTORY_SOURCE=' + repr(inventory) + '\n').encode() + source
    elif action == 'recover-ep16-weekly93-collective':
        scripts = Path(__file__).resolve().parent
        prefix = 'NODE_SOURCE=' + repr((scripts / 'recover_collective16_node.py').read_text(encoding='utf-8')) + '\n'
        prefix += 'VALIDATOR_SOURCE=' + repr((scripts / 'collective_saved_validation.py').read_text(encoding='utf-8')) + '\n'
        prefix += 'STATUS_SOURCE=' + repr((scripts.parent / 'arcvexa/diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n'
        source = prefix.encode() + source
    elif action in ('inspect-ep64-weekly93-failure', 'inspect-weekly93-aicpu-provenance', 'inspect-weekly93-aicpu-packages', 'inspect-weekly93-aicpu-loader'):
        node = Path(__file__).with_name('weekly93_failure_node.py').read_text(encoding='utf-8')
        source = ('NODE_SOURCE=' + repr(node) + '\n').encode() + source
        if action in ('inspect-weekly93-aicpu-provenance', 'inspect-weekly93-aicpu-packages', 'inspect-weekly93-aicpu-loader'):
            source = b'AICPU_PROVENANCE=True\n' + source
        if action == 'inspect-weekly93-aicpu-packages':
            source = b'AICPU_PACKAGE_DETAILS=True\n' + source
        if action == 'inspect-weekly93-aicpu-loader':
            source = b'AICPU_LOADER_DETAILS=True\n' + source
    elif action in ('debug-weekly93', 'resume-debug-weekly93'):
        scripts = Path(__file__).resolve().parent
        prefix = ''
        for variable, name in [('COLLECTIVE_SOURCE', 'probe_cann93_collective_remote.py'),
                               ('COLLECTIVE_WORKER_SOURCE', 'cann93_collective_worker.py'),
                               ('SMOKE_SOURCE', 'dispatch_smoke8_remote.py'),
                               ('WORKER_SOURCE', 'dispatch_ab_bench.py'), ('PROFILE_SOURCE', 'dispatch_profile.py')]:
            prefix += variable + '=' + repr((scripts / name).read_text(encoding='utf-8')) + '\n'
        prefix += 'STATUS_SOURCE=' + repr((scripts.parent / 'arcvexa/diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n'
        if action == 'resume-debug-weekly93':
            prefix += 'RESUME_WEEKLY93_DEBUG=True\n'
        source = prefix.encode() + source
    elif action == 'rollout-weekly93':
        scripts = Path(__file__).resolve().parent
        prefix = ''
        for variable, name in [('NODE_PACKAGE_SOURCE', 'weekly93_rollout_node.py'), ('INSTALL_SOURCE', 'weekly93_install_remote.py'),
                               ('COLLECTIVE_SOURCE', 'probe_cann93_collective_remote.py'),
                               ('COLLECTIVE_WORKER_SOURCE', 'cann93_collective_worker.py'),
                               ('BUILD_SOURCE', 'build_cann93_remote.py'), ('FOCUSED_BUILD_SOURCE', 'focused_build_remote.py'),
                               ('HOST_PATCH_SOURCE', 'vendor/hccl_ubmem_host.patch')]:
            prefix += variable + '=' + repr((scripts / name).read_text(encoding='utf-8')) + '\n'
        prefix += 'STATUS_SOURCE=' + repr((scripts.parent / 'arcvexa/diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n'
        source = prefix.encode() + source
    elif action == 'resume-weekly93-ops':
        prefix = 'RESUME_OPS=True\n'
        prefix += Path(__file__).with_name('resume_package_download.py').read_text(encoding='utf-8') + '\n'
        source = prefix.encode() + source
    elif action == 'inspect-hybrid-toolkit-failure':
        source = b'HYBRID_INSPECTION=True\nTOOLKIT_INSPECTION=True\n' + source
    elif action == 'inspect-hybrid-smoke-failure':
        source = b'HYBRID_INSPECTION=True\n' + source
    elif action in ('probe-collective-cann93', 'probe-collective-weekly93'):
        scripts = Path(__file__).resolve().parent
        prefix = 'WORKER_SOURCE=' + repr((scripts / 'cann93_collective_worker.py').read_text(encoding='utf-8')) + '\n'
        prefix += 'STATUS_SOURCE=' + repr((scripts.parent / 'arcvexa/diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n'
        if action == 'probe-collective-weekly93':
            prefix += 'WEEKLY93_MODE=True\n'
        source = prefix.encode() + source
    elif action == 'build-cann93':
        scripts = Path(__file__).resolve().parent
        prefix = 'FOCUSED_BUILD_SOURCE=' + repr((scripts / 'focused_build_remote.py').read_text(encoding='utf-8')) + '\n'
        prefix += 'HOST_PATCH_SOURCE=' + repr((scripts / 'vendor/hccl_ubmem_host.patch').read_text(encoding='utf-8')) + '\n'
        source = prefix.encode() + source
    elif action == 'scan-cann-saved':
        source = b'REUSE_DISCOVERY=True\n' + source
    elif action == 'focused-resume-env':
        source = b'RESUME_MODE = "env"\n' + source
    elif action == 'focused-resume-math':
        source = b'RESUME_MODE = "math"\n' + source
    elif action == 'probe-jit-toolchain-env':
        source = b'RESUME_CANN_ENV = True\n' + source
    elif action == 'probe-jit-cxx17':
        source = b'CXX17_PROBE = True\n' + source
    elif action == 'focused-build-cxx17':
        status = (Path(__file__).resolve().parent.parent / 'arcvexa/diagnostics/check_npu_status.py').read_text(encoding='utf-8')
        source = ('CXX17_HARNESS=True\nSTATUS_SOURCE=' + repr(status) + '\n').encode() + source
    elif action == 'validate-cxx17-jit':
        status = (Path(__file__).resolve().parent.parent / 'arcvexa/diagnostics/check_npu_status.py').read_text(encoding='utf-8')
        source = ('STATUS_SOURCE=' + repr(status) + '\n').encode() + source
    elif action in ('inspect-occupants', 'inspect-weekly93-occupants'):
        probe = Path(__file__).with_name('inspect_occupants_node.py').read_text(encoding='utf-8')
        source = ('OCCUPANT_SOURCE=' + repr(probe) + '\n').encode() + source
        if action == 'inspect-weekly93-occupants':
            source = b'WEEKLY93_INSPECTION=True\n' + source
    elif action in ('dispatch-smoke8', 'dispatch-smoke8-cann93', 'dispatch-smoke8-cann93-cann92-runtime', 'dispatch-smoke8-hybrid-preload', 'resume-smoke8-hybrid-preload', 'dispatch-smoke8-hybrid-toolkit', 'dispatch-ep64', 'dispatch-ep64-weekly93', 'retry-ep64-weekly93', 'probe-ep64-weekly93-collective', 'probe-ep16-weekly93-collective', 'dispatch-ep16-weekly93', 'dispatch-pairs-weekly93'):
        scripts = Path(__file__).resolve().parent
        prefix = ''
        if action in ('dispatch-ep64-weekly93', 'retry-ep64-weekly93', 'probe-ep64-weekly93-collective', 'probe-ep16-weekly93-collective', 'dispatch-ep16-weekly93', 'dispatch-pairs-weekly93'):
            prefix += 'WEEKLY93_MODE=True\n'
        if action == 'retry-ep64-weekly93':
            prefix += 'RETRY_WEEKLY93_EP64=True\n'
        if action in ('probe-ep64-weekly93-collective', 'probe-ep16-weekly93-collective'):
            prefix += 'COLLECTIVE_ONLY=True\n'
            prefix += 'COLLECTIVE_WORKER_SOURCE=' + repr((scripts / 'cann93_collective_worker.py').read_text(encoding='utf-8')) + '\n'
        if action == 'probe-ep16-weekly93-collective':
            prefix += 'COLLECTIVE_TWO_HOSTS=True\n'
        if action in ('dispatch-ep16-weekly93', 'dispatch-pairs-weekly93'):
            prefix += 'BUSINESS_TWO_HOSTS=True\n'
        if retry_pair34:
            prefix += 'BUSINESS_PAIR=' + repr('34') + '\nRETRY_PAIR34=True\n'
        if stable_pair34:
            prefix += 'STABLE_PAIR34=True\n'
        if continue_idle_pair34:
            prefix += 'CONTINUE_IDLE_PAIR34=True\n'
        if port_range_pair34:
            prefix += 'BUSINESS_PAIR=' + repr('34') + '\nPORT_RANGE_PAIR34=True\n'
        if eight_after_four:
            prefix += 'EIGHT_AFTER_FOUR=True\n'
        if action in ('dispatch-smoke8-cann93', 'dispatch-smoke8-cann93-cann92-runtime', 'dispatch-smoke8-hybrid-preload', 'resume-smoke8-hybrid-preload', 'dispatch-smoke8-hybrid-toolkit'):
            prefix += 'CANN93_MODE=True\n'
        if action in ('dispatch-smoke8-cann93-cann92-runtime', 'dispatch-smoke8-hybrid-preload', 'resume-smoke8-hybrid-preload', 'dispatch-smoke8-hybrid-toolkit'):
            prefix += 'CANN93_BUILD_CANN92_RUNTIME=True\n'
        if action in ('dispatch-smoke8-hybrid-preload', 'resume-smoke8-hybrid-preload', 'dispatch-smoke8-hybrid-toolkit'):
            prefix += 'HYBRID_PRELOAD_OPAPI=True\n'
        if action == 'resume-smoke8-hybrid-preload':
            prefix += 'RESUME_HYBRID_PRELOAD=True\n'
        if action == 'dispatch-smoke8-hybrid-toolkit':
            prefix += 'HYBRID_TOOLKIT=True\n'
            prefix += (scripts / 'hybrid_toolkit.py').read_text(encoding='utf-8') + '\n'
        for variable, path in [('WORKER_SOURCE', scripts / 'dispatch_ab_bench.py'),
                               ('PROFILE_SOURCE', scripts / 'dispatch_profile.py'),
                               ('STATUS_SOURCE', scripts.parent / 'arcvexa/diagnostics/check_npu_status.py')]:
            prefix += variable + '=' + repr(path.read_text(encoding='utf-8')) + '\n'
        if action in ('dispatch-ep64', 'dispatch-ep64-weekly93', 'retry-ep64-weekly93', 'probe-ep64-weekly93-collective', 'probe-ep16-weekly93-collective', 'dispatch-ep16-weekly93', 'dispatch-pairs-weekly93'):
            for variable, name in [('NODE_OPS_SOURCE', 'dispatch_node_ops.py'),
                                   ('NODE_RUNNER_SOURCE', 'dispatch_node_runner.py')]:
                node_source = (scripts / name).read_text(encoding='utf-8')
                if action in ('dispatch-ep64-weekly93', 'retry-ep64-weekly93', 'probe-ep64-weekly93-collective', 'probe-ep16-weekly93-collective', 'dispatch-ep16-weekly93', 'dispatch-pairs-weekly93'):
                    node_source = 'WEEKLY93_MODE=True\n' + node_source
                prefix += variable + '=' + repr(node_source) + '\n'
            prefix += (scripts / 'aggregate_dispatch.py').read_text(encoding='utf-8') + '\n'
        source = prefix.encode() + source
        if action == 'dispatch-pairs-weekly93':
            batch = (scripts / 'weekly93_business_pairs_remote.py').read_text(encoding='utf-8')
            source = ('PAIR_SOURCE=' + repr(source.decode('utf-8')) + '\n' + batch).encode()
            if retry_pairs:
                source = b'RETRY_UNSTARTED_PAIRS=True\n' + source
        if four_host_groups:
            batch = (scripts / 'weekly93_four_host_groups_remote.py').read_text(encoding='utf-8')
            source = ('GROUP_SOURCE=' + repr(source.decode('utf-8')) + '\n' + batch).encode()
    elif action in ('build-dispatch-backend', 'resume-dispatch-backend', 'resume-dispatch-backend-declaration'):
        patch = Path(__file__).resolve().parent / 'vendor/hccl_ubmem_host.patch'
        source = ('HOST_PATCH_SOURCE=' + repr(patch.read_text(encoding='utf-8')) + '\n').encode() + source
        declaration = Path(__file__).resolve().parent / 'vendor/hcomm_remote_mems_compat.hpp'
        source = ('HCOMM_REMOTE_DECLARATION=' + repr(declaration.read_text(encoding='utf-8')) + '\n').encode() + source
        if action in ('resume-dispatch-backend', 'resume-dispatch-backend-declaration'):
            source = b'RESUME_HOST_CHECK=True\n' + source
        if action == 'resume-dispatch-backend-declaration':
            source = b'RESUME_DECLARATION=True\n' + source
    elif action in ('deploy-benchmark', 'deploy-benchmark-cxx17', 'resume-benchmark-cxx17'):
        scripts = Path(__file__).resolve().parent
        prefix = ''
        for variable, path in [('BENCH_SOURCE', scripts / 'clock_bench.py'),
                               ('NODE_RUNNER_SOURCE', scripts / 'node_runner.py'),
                               ('NODE_OPS_SOURCE', scripts / 'node_ops.py'),
                               ('STATUS_SOURCE', scripts.parent / 'arcvexa/diagnostics/check_npu_status.py')]:
            prefix += variable + '=' + repr(path.read_text(encoding='utf-8')) + '\n'
        prefix += (scripts / 'aggregate_clock.py').read_text(encoding='utf-8') + '\n'
        if action in ('deploy-benchmark-cxx17', 'resume-benchmark-cxx17'):
            prefix += 'CXX17_BENCH=True\n'
        if action == 'resume-benchmark-cxx17':
            prefix += 'RESUME_PREFLIGHT=True\n'
        source = prefix.encode() + source
    if retry_pairs:
        action = 'retry-pairs-weekly93'
    if retry_pair34:
        action = 'retry-pair34-weekly93'
    if stable_pair34:
        action = 'wait-stable-pair34-weekly93'
    if continue_idle_pair34:
        action = 'continue-wait-pair34-weekly93'
    if port_range_pair34:
        action = 'probe-pair34-ports-weekly93'
    if four_host_groups:
        action = 'dispatch-four-host-groups-weekly93'
    if eight_after_four:
        action = 'dispatch-eight-after-four-weekly93'
    with (base / ('exp-pr1-' + action + '-180.log')).open('wb') as log:
        try:
            p = subprocess.run([context['ssh'], '-i', str(key), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                                '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=accept-new',
                                'root@141.61.54.180', 'python3 -B -'],
                               input=source, env=env,
                               stdout=subprocess.PIPE, stderr=log, timeout=timeout)
            log.write(p.stdout)
            report = json.loads(p.stdout)
            report.update(host='141.61.54.180', ssh_exit_code=p.returncode)
        except Exception as exc:
            report = dict(status='failed', error_type=type(exc).__name__, reason='read_saved_' + action + '_log')
    (base / ('exp-pr1-' + action + '-result.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    if report.get('status') == 'passed' and report.get('ssh_exit_code') == 0:
        print(json.dumps(report))
    else:
        print(json.dumps(report, indent=2), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
