"""Green-PC source transfer, Host build, and CPU-only preparation of native PR43 kernels."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from transport import BASE, WORK, ROOT, TASK, CONTAINER, COMMIT, command, rpc, inside, stage_files


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    state_path = WORK / 'prepare-state.json'
    state = {'stage': 'pc_fetch', 'pass_': False, 'commit': COMMIT, 'pr_source_modified': False,
             'npu_operator_launched': False, 'occupancy_checked': False, 'state_path': str(state_path)}
    def save():
        state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    try:
        save()
        source = BASE / 'pc-source/DeepGEMM-Ascend'
        command(['git', '-c', 'http.sslVerify=false', '-C', str(source), 'fetch', '--no-tags',
                 'https://github.com/baimangmang3/DeepGEMM-Ascend-public.git', COMMIT], 180)
        reference = 'refs/cross-zone/pr43-44dfea9'
        command(['git', '-C', str(source), 'update-ref', reference, COMMIT])
        bundle = WORK / 'pr43-44dfea9.bundle'
        command(['git', '-C', str(source), 'bundle', 'create', str(bundle), reference])
        command(['git', '-C', str(source), 'bundle', 'verify', str(bundle)])
        state['bundle_sha256'] = hashlib.sha256(bundle.read_bytes()).hexdigest()
        names = ['csrc/apis/mega_moe.hpp', 'csrc/jit_kernels/mega_moe.hpp', 'csrc/backends/hccl.hpp',
                 'csrc/backends/urma.hpp', 'deep_gemm/include/deep_gemm/mega_moe.hpp',
                 'deep_gemm/include/deep_gemm/layout/mega_moe.hpp', 'deep_gemm/include/deep_gemm/dispatch_pair.hpp',
                 'deep_gemm/include/deep_gemm/comm/mega_moe.hpp', 'deep_gemm/include/deep_gemm/comm/combine_qp_layout.hpp',
                 'deep_gemm/include/deep_gemm/scheduler/mega_moe.hpp', 'deep_gemm/mega/inference.py',
                 'deep_gemm/mega/pod_union_policy.py', 'tests/test_mega_moe.py', 'deep_gemm/__init__.py', 'setup.py']
        contracts = {name: hashlib.sha256(command(['git', '-C', str(source), 'show', COMMIT + ':' + name])).hexdigest() for name in names}
        state['source_contract_sha256'] = contracts
        directory = Path(__file__).parent
        stage_files('141.61.94.99', [(bundle, TASK + '/source.bundle'),
                    (directory / 'offline_cache.py', TASK + '/offline_cache.py'),
                    (directory / 'cache_tools.py', TASK + '/cache_tools.py')])
        cfg = {'root': ROOT, 'task': TASK, 'commit': COMMIT, 'contracts': contracts,
               'bundle_sha256': state['bundle_sha256']}
        program = (directory / 'prepare_server.py').read_text().replace('CFG = {}', 'CFG = ' + repr(cfg), 1)
        state['stage'] = 'host_and_offline_device_build'; save()
        result = inside('141.61.94.99', program, timeout=1000, shell=True)
        state['build_result'] = result
        if not result.get('pass_'):
            state['stage'] = 'prepare_failed'; save()
            print(json.dumps({k: v for k, v in state.items() if k != 'source_contract_sha256'}, ensure_ascii=False))
            return 1
        host_archive = '/tmp/codex-pr43-44dfea9-prepared.tar.gz'
        rpc('141.61.94.99', 'import subprocess,json\n'
            f'p=subprocess.run(["docker","cp",{CONTAINER + ":" + result["archive"]!r},{host_archive!r}],capture_output=True,text=True,timeout=60)\n'
            'assert p.returncode==0,p.stderr[-600:]\nprint(json.dumps({"pass":True}))\n', 75)
        from transport import copy
        archive = WORK / 'prepared-runtime.tar.gz'
        copy('root@141.61.94.99:' + host_archive, archive)
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == result['archive_sha256']
        state.update(stage='host_and_offline_device_ready', pass_=True, pc_runtime_archive=str(archive))
        save()
        export = {k: v for k, v in state.items() if k != 'source_contract_sha256'}
        print(json.dumps(export, ensure_ascii=False))
        return 0
    except Exception as exc:
        state.update(failed_stage=state['stage'], stage='prepare_incomplete', error_type=type(exc).__name__, error=str(exc)[:1600])
        save(); print(json.dumps({k: v for k, v in state.items() if k != 'source_contract_sha256'}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
