"""以原节点回执及原 worker 哈希绑定历史 rank 文件，只读恢复 EP16 结果。"""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
CANN = Path('/home/c00996840/pkg/cann-9.3.0')
RUN_ID = 'dispatch-ab-ep64-weekly93-collective16-20261205_024735'
WORKER_SHA = 'bf1a127dba7f3f020f2fc4bd339af78c66bcdd97646153b101c695f3b56f6d8f'


def main():
    output = ROOT / 'run' / RUN_ID
    base = ROOT / '.exp-validation' / RUN_ID
    source = (base / 'collective_worker.py').read_text()
    assert hashlib.sha256(source.encode()).hexdigest() == WORKER_SHA, 'saved_worker_source_mismatch'
    owner = json.loads((output / 'node-owner.json').read_text())
    done = json.loads((output / 'node-result.json').read_text())
    assert owner['run_id'] == done['run_id'] == RUN_ID
    assert owner['node_rank'] == done['node_rank'] == NODE_INDEX
    assert done['status'] == 'passed' and done['torchrun_exit_code'] == 0 and not done['forced_kill']
    rows = [json.loads(path.read_text()) for path in output.glob('rank-*.json')]
    count = validate_saved_ranks(rows, NODE_INDEX, 16)
    assert all(row.get('run_id', RUN_ID) == RUN_ID for row in rows)
    maps = [row['loaded_libraries'] for row in rows]
    assert maps[0] and all(row == maps[0] for row in maps), 'saved_runtime_maps_differ'
    for library in maps[0]:
        path = Path(library['path'])
        assert path.resolve().is_relative_to(CANN.resolve()), 'saved_runtime_not_weekly'
        assert hashlib.sha256(path.read_bytes()).hexdigest() == library['sha256'], 'runtime_library_changed_since_probe'
    active = []
    for pid in {owner['torchrun_pid']} | {row['pid'] for row in rows}:
        proc = Path('/proc') / str(pid)
        if not proc.exists():
            continue
        try:
            command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            if RUN_ID in command or (proc / 'cwd').resolve() == base:
                active.append(pid)
        except OSError:
            pass
    assert not active, 'owned_probe_processes_still_present'
    inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                     environments=[dict(name='recovered-collective16-local', ssh='local')])
    probe = subprocess.run(['python3', '-B', '-c', STATUS_SOURCE, '-'], input=json.dumps(inventory).encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    occupancy = json.loads(probe.stdout)
    report = dict(status='passed', read_only=True, run_id=RUN_ID, node_index=NODE_INDEX,
        node_exit_code=done['torchrun_exit_code'], ranks_passed=count, cleanup_completed=count,
        default_all_gather_passed=count, reference_all_gather_passed=count, all_gather_object_passed=count,
        world=16, payload_bytes=2304, worker_sha256=WORKER_SHA, runtime_libraries_all_weekly=True,
        business_modules_loaded=False, live_owned_pids=active, current_safe_to_use=probe.returncode == 0 and occupancy.get('safe_to_use') is True,
        tests_restarted=False, processes_terminated=False)
    (output / 'recovered-collective-validation.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
