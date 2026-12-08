"""Check and clear the requested 16 devices, then run a single clock-aligned EP16 batch."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
import traceback

def device_occupants(device):
    process_text = subprocess.check_output(
        ["npu-smi", "info", "-t", "proc-mem", "-i", str(device)], text=True, timeout=10,
    )
    assert re.search(rf"NPU ID\s*:\s*{device}\b", process_text), f"NPU {device} identity unknown"
    found = {int(pid) for pid in re.findall(r"Process id\s*:\s*(\d+)", process_text, re.I)}
    assert found or "No process in device" in process_text, f"NPU {device} occupancy unknown"
    return found


def occupants():
    with ThreadPoolExecutor(max_workers=8) as pool:
        return set().union(*pool.map(device_occupants, range(16)))


def start_time(pid):
    try:
        stat = (Path("/proc") / str(pid) / "stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    return stat.rsplit(") ", 1)[1].split()[19]


def clear_occupants(pids, follow_original_pids=False):
    assert all(pid > 1 and pid not in (os.getpid(), os.getppid()) for pid in pids)
    original = {pid: start_time(pid) for pid in pids}
    report = {}
    for sig, name in ((signal.SIGTERM, "term_sent"), (signal.SIGKILL, "kill_sent")):
        report[name] = 0
        # A transient NPU process sample can omit a surviving process.
        candidates = original.keys() if follow_original_pids else occupants() & original.keys()
        for pid in sorted(candidates):
            identity = original[pid]
            if identity is None or start_time(pid) != identity:
                continue
            try:
                os.kill(pid, sig)
                report[name] += 1
            except ProcessLookupError:
                pass
        if report[name]:
            time.sleep(4)
    return report


root = Path(sys.argv[1])
revision, batch, attempt = sys.argv[2:5]
selection = sys.argv[5] if len(sys.argv) > 5 else '50'
bound_peer = selection == 'bound-peer'
percent = None if bound_peer else (float(selection) if '.' in selection else int(selection))
settle_seconds = int(sys.argv[6]) if len(sys.argv) > 6 else 0
wait_idle_seconds = int(sys.argv[7]) if len(sys.argv) > 7 else 0
profile_mode = sys.argv[8] if len(sys.argv) > 8 else 'full'
assert profile_mode in ('full', 'core-total')
build = root / 'dispatch-build'
case = root / f'bs{batch}-{profile_mode}-rdma{selection}-{attempt}'
assert (root / 'build-revision').read_text().strip() == revision
assert not case.exists()
release = root / 'source' / 'dispatch' / 'dispatch-release'


def available_port():
    for port in range(17000, 47000, 1500):
        try:
            for offset in range(1300):
                with socket.socket() as probe:
                    probe.bind(('0.0.0.0', port+offset))
        except OSError:
            continue
        return port
    raise RuntimeError('coordination ports unavailable')


port = available_port()
cleanup = dict(term_sent=0, kill_sent=0)


def release_test_devices():
    for _ in range(6):
        active = occupants()
        if not active:
            break
        for key, count in clear_occupants(active, follow_original_pids=True).items():
            cleanup[key] += count
    (root / (case.name + '-cleanup.json')).write_text(json.dumps(cleanup))
    assert not occupants(), 'NPU occupation persists after cleanup'


def wait_for_idle_devices(phase):
    start = time.monotonic()
    deadline = start + wait_idle_seconds
    idle_since = None
    while time.monotonic() < deadline:
        if occupants():
            idle_since = None
        else:
            now = time.monotonic()
            if idle_since is None:
                idle_since = now
            if now - idle_since >= settle_seconds:
                print(f'{phase}: devices idle after {now-start:.1f} s')
                return
        time.sleep(2)
    raise RuntimeError(f'NPU devices remained occupied during {phase}')


clock_install = '/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install'
driver = release/'tests/hardware/run_dispatch_ep16.py'
sys.path.insert(0, str(driver.parent))
import run_dispatch_ep16

calibrate_local = run_dispatch_ep16.calibrate_local


def monitor_warmup(gate_class, progress_path, warmup):
    original = gate_class.arrive
    progress = dict(completed_warmup_rounds=0, scheduled_clock_targets=0,
                    pending_warmup_round=None)

    def arrive(gate, row):
        response = original(gate, row)
        if row.get('node') != 0 or row.get('phase') not in ('clock_target', 'clock_warmup_completed'):
            return response
        if row['phase'] == 'clock_target':
            progress['scheduled_clock_targets'] += 1
        else:
            progress['completed_warmup_rounds'] += 1
        completed = progress['completed_warmup_rounds']
        scheduled = progress['scheduled_clock_targets']
        progress['pending_warmup_round'] = completed + 1 if completed < warmup and scheduled > completed else None
        progress['last_control_phase'] = row['phase']
        progress['sequence'] = row['sequence']
        temporary = progress_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(progress), encoding='utf-8')
        temporary.replace(progress_path)
        return response

    gate_class.arrive = arrive
    return progress


# 只在控制器记录全 rank 已完成的预热边界，不修改 Kernel 或设备计时。
warmup_progress = monitor_warmup(run_dispatch_ep16.Gate, case / 'warmup-progress.json', 10)


def calibrate_then_check_devices(args, nics):
    calibrate_local(args, nics)
    if wait_idle_seconds:
        wait_for_idle_devices('post-calibration')
        return
    release_test_devices()
    if not settle_seconds:
        return
    deadline = time.monotonic() + 45
    idle_since = time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(1)
        if occupants():
            release_test_devices()
            idle_since = time.monotonic()
        elif time.monotonic() - idle_since >= settle_seconds:
            return
    raise RuntimeError('NPU devices did not stay idle after clock calibration')


run_dispatch_ep16.calibrate_local = calibrate_then_check_devices
sys.argv = [str(driver),
           '--build', str(build), '--case-dir', str(root/'fixtures/ep16'), '--output', str(case),
           '--port', str(port), '--bs', batch, '--profile-mode', profile_mode, '--warmup', '10',
           '--measured', '50', '--clock-install', clock_install,
           *(['--rdma-bound-peer'] if bound_peer else ['--rdma-two-hop-percent', selection]),
           '--nics', *(f'hrn5_{device // 2}' for device in range(16))]
with (root / (case.name + '-controller.log')).open('w') as log, redirect_stdout(log), redirect_stderr(log):
    try:
        if wait_idle_seconds:
            wait_for_idle_devices('pre-calibration')
        else:
            release_test_devices()
        run_dispatch_ep16.main()
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
summary = json.loads((case/'summary.json').read_text())
assert (summary['passed'] and summary['clock_aligned'] and summary['round_end_barrier']
        and summary['profile_mode'] == profile_mode
        and summary['stage_details_enabled'] == (profile_mode == 'full')
        and summary['bs']==int(batch) and summary['warmup']==10 and summary['measured']==50)
if bound_peer:
    assert summary['rdma_mode'] == 'bound-peer'
else:
    assert summary['rdma_two_hop_percent'] == percent
trace = case / 'dispatch.last.trace.json'
encoded = trace.read_bytes()
events = json.loads(encoded)['traceEvents']
assert {event['pid'] for event in events if event['name']=='Round barrier'} == set(range(16))
result = dict(
    revision=revision, bs=int(batch), cleanup=cleanup, profile_mode=profile_mode,
    warmup_progress=warmup_progress,
    rank_mean_us=round(summary['rank_mean_us'], 3),
    round_max_mean_us=round(summary['round_rank_max_mean_us'], 3),
    round_max_p95_us=round(summary['round_rank_max_p95_us'], 3),
    skew_us=round(summary['max_rank_start_skew_us'], 3),
    route_sha256=summary['route_sha256'], trace=str(trace),
    trace_sha=hashlib.sha256(encoded).hexdigest(),
    **({'mode': selection} if bound_peer else {'percent': percent}),
)
assert result['route_sha256']
if profile_mode == 'core-total':
    assert summary['event_count'] == 0
    assert all(event['ph'] in ('M', 'X') and event.get('cat') != 'internal' for event in events)
    assert {(event['pid'], event['tid']) for event in events if event['name'] == 'Dispatch'} == {
        (rank, core) for rank in range(16) for core in range(56)
    }
    result.update(stage_details_enabled=False, event_count=0, clock_aligned=True,
                  round_end_barrier=True)
    print(json.dumps(result, separators=(',', ':')))
    raise SystemExit(0)

spans = {name: [event['dur'] for event in events if event['name']==name] for name in
         ('WQE write to doorbell', 'Doorbell to tail CQE')}
senders = {(rank, core) for rank in range(16) for core in range(24)}
doorbells = {}
mem_sends = defaultdict(dict)
polls = {}
for event in events:
    core = event['pid'], event['tid']
    if event['ph'] != 'i' or core not in senders:
        continue
    marker = event['args']['event']
    queue = (*core, event['args']['route'])
    if marker == 109:
        doorbells[queue] = event['ts']
    if marker == 110:
        polls[queue] = event['ts']
    if marker == 64:
        mem_sends[core].setdefault(marker, event['ts'])
    if marker == 1547:
        mem_sends[core][marker] = event['ts']
assert set(mem_sends) == senders
assert set(doorbells) == set(polls)
assert len(doorbells) == len(spans['Doorbell to tail CQE'])
if bound_peer or percent:
    assert all(spans.values())
else:
    assert not any(spans.values()) and not doorbells
for queue, doorbell in doorbells.items():
    core = queue[:2]
    assert doorbell <= mem_sends[core][64] <= mem_sends[core][1547] <= polls[queue]
durations = [track[1547]-track[64] for track in mem_sends.values()]
assert min(durations) >= 0
mem_send_mean = round(sum(durations)/len(durations), 3)
mem_send_max = round(max(durations), 3)
rdma_aivs = len({queue[:2] for queue in doorbells})
if bound_peer:
    peer_offsets = (6, 7, 10, 11, 14, 15)
    assert all(peer == (rank ^ peer_offsets[core % 6]) for rank, core, peer in doorbells)
    assert len(doorbells) == rdma_aivs
doorbells = list(doorbells.values())
poll_us = [event['dur'] for event in events if event['name'] == 'cq_poll'
           and (event['pid'], event['tid']) in senders]
assert len(poll_us) == len(doorbells)
intervals = defaultdict(list)
sender_events = defaultdict(dict)
for event in events:
    key = event['pid'], event['tid']
    if key not in senders:
        continue
    if event['ph'] == 'i':
        marker = event['args']['event']
        if marker in (60, 61, 12, 13, 1548, 1549, 1550, 1551, 1574, 1575, 1624, 1642, 1643):
            sender_events[key].setdefault(marker, event['ts'])
    elif event['ph'] == 'X' and event['name'] in ('wqe_encode', 'submit_window', 'doorbell',
            'source_plan_compute', 'relay_plan_compute', 'relay_route_wait', 'relay_bitmap_wait'):
        intervals[event['name']].append(event['dur'])
if any(1642 in row for row in sender_events.values()):
    assert set(sender_events) == senders
    order = (1642, 1643, 1574, 1575, 1624)
    for row in sender_events.values():
        assert set(order) <= row.keys()
        assert all(row[first] <= row[last] for first, last in zip(order, order[1:]))
    result.update(relay_control_issued_before_task_batch=True, relay_control_sender_count=len(senders))
for name, first, last in (('source_plan', 60, 61), ('relay_plan', 12, 13),
                          ('candidate_prefix_sync', 1548, 1549), ('qp_task_collect', 1550, 1551)):
    values = [row[last]-row[first] for row in sender_events.values() if first in row and last in row]
    if values:
        intervals[name] = values
timings = {}
for name, values in intervals.items():
    assert min(values) >= 0
    timings[name] = [round(sum(values)/len(values), 3), round(max(values), 3)]
worker_logs = [(case / f'rank{rank}/worker.log').read_text(errors='replace') for rank in range(16)]
sq_retries = [int(match.group(1)) for log in worker_logs
              if (match := re.search(r'retrying with ([0-9]+) Send WRs per SQ', log))]
assert not sq_retries or len(sq_retries) == 16 and len(set(sq_retries)) == 1
result.update(
    mem_send_us=dict(mean=mem_send_mean,max=mem_send_max,aivs=len(mem_sends)),
    doorbell_us=dict(mean=round(sum(doorbells)/len(doorbells),3),
                     max=round(max(doorbells),3)) if doorbells else None,
    rdma_last={name: dict(count=len(values), mean_us=round(sum(values)/len(values),3),
                         max_us=round(max(values),3)) for name,values in spans.items() if values},
    rdma_aivs=rdma_aivs, rdma_active_qps=len(doorbells),
    sq_retry_max_wr=sq_retries[0] if sq_retries else None, cq_poll_mean_us=round(sum(poll_us)/len(poll_us),3) if poll_us else None,
    timing_mean_max_us=timings,
)
# Export only numeric Planning summaries. The full trace stays on the green workstation.
planning = defaultdict(lambda: defaultdict(list))
for event in events:
    marker = event.get('args', {}).get('event', 0)
    if event['ph'] == 'X' and 1560 <= marker <= 1646:
        role = 'sender' if event['tid'] < 24 else 'receiver'
        assert event['dur'] >= 0
        planning[role][event['name']].append(event['dur'])
if planning:
    result['planning_detail_columns'] = ['samples', 'mean_us', 'max_us']
    result['planning_details'] = {
        role: {name: [len(values), round(sum(values) / len(values), 3), round(max(values), 3)]
               for name, values in phases.items()}
        for role, phases in planning.items()
    }
print(json.dumps(result, separators=(',', ':')))
