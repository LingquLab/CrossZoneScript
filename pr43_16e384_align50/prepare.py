"""Green-PC EP16/E384 offline preparation and existing-container inventory, without occupancy checks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from transport import BASE, WORK, ROOT, TASK, CONTAINER, COMMIT, HOSTS, rpc, inside, copy, stage_files
from run import inventory


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    state_path = WORK / 'prepare-state.json'
    state = dict(stage='prepare_ep16_e384', pass_=False, commit=COMMIT, pr_source_modified=False,
                 test_started=False, npu_operator_launched=False, occupancy_checked=False,
                 state_path=str(state_path), parameters=dict(world=16, bs=256, topk=6, num_experts=384,
                    experts_per_rank=24, hidden=5120, intermediate_hidden=2304, shared_experts=1,
                    routing='balanced', timer=False, warmups=50, iterations=50, clock_alignment=True, clock_align_lead_us=200000))
    def save():
        state['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
        state_path.write_text(json.dumps(state, indent=2))
    try:
        previous_work = BASE.parent / 'pr43-44dfea9-16p-bs256-e384-948612e9'
        previous = json.loads((previous_work / 'prepare-state.json').read_text())
        tested = json.loads((previous_work / 'benchmark-state.json').read_text())
        assert previous['pass_'] and tested['pass_'] and previous['commit'] == tested['commit'] == COMMIT
        contracts = dict(previous['source_contract_sha256'])
        from transport import command
        source = BASE / 'pc-source/DeepGEMM-Ascend'
        for name in ('csrc/jit_kernels/clock_align.hpp', 'deep_gemm/include/deep_gemm/clock_align.hpp', 'deep_gemm/mega/clock_align.py', 'deep_gemm/mega/timer.py'):
            contracts[name] = hashlib.sha256(command(['git', '-C', str(source), 'show', COMMIT + ':' + name])).hexdigest()
        state['source_contract_sha256'] = contracts
        with ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(inventory, HOSTS))
        state['runtime_inventory'] = [dict(host=h, **v) for h, v in zip(HOSTS, values)]
        state['running_container_hosts'] = [h for h, v in zip(HOSTS, values) if v['container_running']]
        save()
        assert '141.61.94.99' in state['running_container_hosts'], 'Existing build container unavailable'
        directory = Path(__file__).parent
        stage_files('141.61.94.99', [(directory / 'offline_cache.py', TASK + '/offline_cache.py'),
                                   (directory / 'cache_tools.py', TASK + '/cache_tools.py')])
        cfg = dict(task=TASK, commit=COMMIT, contracts=contracts,
                   prior_snapshot=previous['build_result']['snapshot'],
                   native_sha256=previous['build_result']['native_sha256'])
        program = (directory / 'prepare_server.py').read_text().replace('CFG = {}', 'CFG = ' + repr(cfg), 1)
        result = inside('141.61.94.99', program, 600, shell=True)
        state['build_result'] = result
        assert result['pass_'], 'Offline EP16/E384 preparation failed; see build-result.json'
        remote_archive = '/tmp/codex-pr43-44dfea9-16p-e384-align50-prepared.tar.gz'
        rpc('141.61.94.99', 'import subprocess,json\n'
            f'p=subprocess.run(["docker","cp",{CONTAINER + ":" + result["archive"]!r},{remote_archive!r}],capture_output=True,text=True,timeout=60)\n'
            'assert p.returncode==0,p.stderr[-600:]\nprint(json.dumps(dict(pass_=True)))\n', 75)
        archive = WORK / 'prepared-runtime.tar.gz'
        copy('root@141.61.94.99:' + remote_archive, archive)
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == result['archive_sha256']
        state.update(stage='ep16_e384_offline_preparation_complete', pass_=True, pc_runtime_archive=str(archive),
                     at_least_two_containers_running=len(state['running_container_hosts']) >= 2)
        save()
        print(json.dumps({k:v for k,v in state.items() if k != 'source_contract_sha256'}))
        return 0
    except Exception as exc:
        state.update(failed_stage=state['stage'], stage='preparation_incomplete', error_type=type(exc).__name__, error=str(exc)[-1200:])
        save(); print(json.dumps({k:v for k,v in state.items() if k != 'source_contract_sha256'}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
