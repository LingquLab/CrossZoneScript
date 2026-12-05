"""只读核对本节点双机启动门禁失败、已登记进程和当前卡占用。"""
import concurrent.futures
import json
from pathlib import Path
import re


def main():
    root = Path('/home/c00996840/ai/exp')
    output = root / 'run' / RUN_ID
    base = root / '.exp-validation' / RUN_ID
    owner = json.loads((output / 'node-owner.json').read_text()) if (output / 'node-owner.json').is_file() else {}
    done = json.loads((output / 'node-result.json').read_text()) if (output / 'node-result.json').is_file() else {}
    assert done and done['run_id'] == RUN_ID and done['status'] == 'failed'
    if owner:
        assert owner['run_id'] == RUN_ID
    ranks = [json.loads(path.read_text()) for path in output.glob('rank-*.json')]
    assert all(row['run_id'] == RUN_ID for row in ranks)
    pids = {row['pid'] for row in ranks}
    pids.update(row[key] for row in (owner, done) for key in ('owner_pid', 'torchrun_pid') if key in row)
    live_owned, unknown = [], []
    for pid in pids:
        proc = Path('/proc') / str(pid)
        if not proc.exists():
            continue
        try:
            command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            if RUN_ID in command or (proc / 'cwd').resolve(strict=True) == base:
                live_owned.append(pid)
        except OSError:
            if proc.exists():
                unknown.append(pid)
    helpers = dict(__name__='occupancy_helpers', OWNED_PATHS=[str(base), str(output)])
    exec(compile(OCCUPANT_SOURCE, '<occupancy-helpers>', 'exec'), helpers)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        devices = list(pool.map(helpers['inspect'], range(8)))
    complete = all(d['state'] in ('idle', 'busy') for d in devices) and not unknown
    active = {p['pid']:p for d in devices for p in d['processes']}
    report = dict(status='passed' if complete else 'failed', inspection_complete=complete,
        run_id=RUN_ID, read_only=True, completion_recorded=True,
        node_reason=done.get('reason'), forced_kill=done.get('forced_kill'),
        torchrun_started=any('torchrun_pid' in row for row in (owner, done)),
        ranks_reported=len(ranks), rank_stages=sorted({r['stage'] for r in ranks}),
        live_owned_pids=live_owned, process_identity_unknown=unknown,
        current_safe_to_use=all(d['state'] == 'idle' for d in devices),
        nonidle_devices=[d['device'] for d in devices if d['state'] != 'idle'],
        occupant_names=sorted({p.get('process_name', 'unavailable') for p in active.values()}),
        owned_occupant_pids=[p['pid'] for p in active.values() if p.get('belongs_to_exp_benchmark') is True],
        tests_restarted=False, processes_terminated=False)
    if globals().get('READ_TORCHRUN_ERRORS', False):
        path = output / 'torchrun.log'
        errors = []
        if path.is_file():
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 1048576))
                raw = stream.read(1048576).decode(errors='replace')
            selected = [line[:400] for line in raw.splitlines() if re.search(
                r'Error|Exception|error:|not found|No such|failed|timed out|Timeout|EADDRINUSE|Address already', line)
                and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
            selected = list(dict.fromkeys(selected))
            errors = selected[:6] + selected[-6:] if len(selected) > 12 else selected
        report.update(torchrun_exit_code=done.get('torchrun_exit_code'), node_error_type=done.get('error_type'),
            launch_safe_to_use=done.get('launch_safe_to_use'), torchrun_log_found=path.is_file(),
            error_excerpt=errors, release_marker_found=(output / 'launch-release.json').is_file())
    (output / 'pair-launch-inspection.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
