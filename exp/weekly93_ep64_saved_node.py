"""只读验证已完成的 EP64 rank 样本、清理记录、进程归属与当前占用。"""
import concurrent.futures
import hashlib
import json
from pathlib import Path

ROOT = Path('/home/c00996840/ai/exp')
CANN = Path('/home/c00996840/pkg/cann-9.3.0')
RUN_ID = 'dispatch-ab-ep64-weekly93-20261205_121513'


def main():
    output = ROOT / 'run' / RUN_ID
    base = ROOT / '.exp-validation' / RUN_ID
    owner = json.loads((output / 'node-owner.json').read_text())
    done = json.loads((output / 'node-result.json').read_text())
    assert owner['run_id'] == done['run_id'] == RUN_ID
    assert owner['node_rank'] == done['node_rank'] == NODE_INDEX
    assert done['status'] == 'passed' and done['torchrun_exit_code'] == 0 and done['forced_kill'] is False
    assert done['hccl_npu_socket_port_range'] == '31000-31127'
    ranks = [json.loads(path.read_text()) for path in output.glob('rank-*.json')]
    assert len(ranks) == 8 and {r['rank'] for r in ranks} == set(range(NODE_INDEX*8, NODE_INDEX*8+8))
    for row in ranks:
        assert row['run_id'] == RUN_ID and row['world'] == 64
        assert row['status'] == 'passed' and row['stage'] == 'completed' and row['cleanup_completed'] is True
        assert row['correctness_passed'] and row['backend_error_status_clear']
        assert all(row['cleanup'].get(key) is True for key in ('device_synchronized', 'ep_buffer_destroyed',
            'clock_lease_released', 'reference_group_destroyed', 'default_group_destroyed'))
    maps = [r['loaded_runtime_libraries_after_test'] for r in ranks]
    assert maps[0] and all(row == maps[0] for row in maps), 'saved_runtime_maps_differ'
    for library in maps[0]:
        path = Path(library['path'])
        assert path.resolve().is_relative_to(CANN.resolve())
        assert hashlib.sha256(path.read_bytes()).hexdigest() == library['sha256']
    if globals().get('SAMPLES_ONLY', False):
        print(json.dumps(dict(status='passed', run_id=RUN_ID, node_index=NODE_INDEX, ranks=ranks)))
        return 0
    pids = {r['pid'] for r in ranks} | {owner['torchrun_pid']}
    if owner.get('owner_pid'):
        pids.add(owner['owner_pid'])
    for pid in pids:
        proc = Path('/proc') / str(pid)
        if not proc.exists():
            continue
        try:
            command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            cwd = (proc / 'cwd').resolve(strict=True)
        except FileNotFoundError:
            assert not proc.exists(), 'saved_process_identity_unknown'
            continue
        assert RUN_ID not in command and cwd != base, 'saved_owned_process_still_present'
    helpers = dict(__name__='occupancy_helpers', OWNED_PATHS=[str(base), str(output)])
    exec(compile(OCCUPANT_SOURCE, '<occupancy-helpers>', 'exec'), helpers)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        devices = list(pool.map(helpers['inspect'], range(8)))
    active = {p['pid']:p for d in devices for p in d['processes']}
    complete = all(d['state'] in ('idle', 'busy') for d in devices)
    busy_unrelated = bool(active) and all(p.get('belongs_to_exp_benchmark') is False for p in active.values())
    report = dict(status='passed' if complete else 'failed', inspection_complete=complete, read_only=True,
        run_id=RUN_ID, node_index=NODE_INDEX, ranks_passed=8, cleanup_completed=8,
        node_exit_code=done['torchrun_exit_code'], live_owned_pids=[],
        nonidle_devices=[d['device'] for d in devices if d['state'] != 'idle'],
        occupant_names=sorted({p.get('process_name', 'unavailable') for p in active.values()}),
        current_occupant_pids=sorted(active), current_busy_all_unrelated=busy_unrelated,
        owned_occupant_pids=[p['pid'] for p in active.values() if p.get('belongs_to_exp_benchmark') is True],
        unknown_occupant_pids=[p['pid'] for p in active.values() if p.get('belongs_to_exp_benchmark') is None],
        runtime_libraries_all_weekly=True, tests_restarted=False, processes_terminated=False)
    (output / 'completed-ep64-inspection.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(dict(report, ranks=ranks)))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
