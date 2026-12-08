"""读取固定安装、命令和全部 SDK 采集，返回阶段统计及校验计数。"""
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import time


root = Path(sys.argv[1]).resolve()
manifest = json.loads((root / 'manifest.json').read_text())
assert manifest['revision'] == sys.argv[2] and manifest['profile_off_byte_identical']
off = Path(manifest.get('profile_off_kernel', str(root / 'off-build/src/collectives/tilexr_alltoall_mem_sentinel_kernel.o')))
assert hashlib.sha256(off.read_bytes()).hexdigest() == manifest['profile_off_sha256']
for artifact in manifest['artifacts'].values():
    assert hashlib.sha256(Path(artifact['path']).read_bytes()).hexdigest() == artifact['sha256']
install = Path(manifest['install'])
active = []
for process in Path('/proc').iterdir():
    if not process.name.isdigit() or int(process.name) == os.getpid():
        continue
    try:
        argv = (process / 'cmdline').read_bytes().decode(errors='replace').split('\0')
        if any(a.startswith(str(install) + '/') or a == str(root / 'profile_runner.py') for a in argv):
            active.append(int(process.name))
    except OSError:
        pass
deadline = time.monotonic() + 150
while active and time.monotonic() < deadline:
    # 只观察已经记录的 PID，不发送信号，也不改写矩阵状态。
    time.sleep(3)
    active = [pid for pid in active if Path(f'/proc/{pid}').exists()]
if active:
    print(json.dumps({'status': 'waiting', 'active_task_pids': active, 'npu_tests_started': False}))
    sys.exit(0)
sys.path.insert(0, str(root / 'source/tools/profiling/python'))
from tilexr_profiling.pairing import load_profile_run

state = json.loads((root / 'results/state.json').read_text())
assert set(state) == {f'r{repeat}-p{size}' for repeat in range(3) for size in (2048, 32768, 33280)}
captures = files = lane_captures = max_records = 0
rows = []
for label, point in sorted(state.items()):
    assert point['status'] == 'passed' and point['complete'] and point['dropped_records'] == 0
    size = point['peer_bytes']
    folder = root / 'results' / label
    command = json.loads((folder / 'command.json').read_text())
    assert command[0] == str(install / 'bin/tilexr-unitest')
    for key, value in (('--mode', 'correctness'), ('--iterations', '3'),
                       ('--check-schedule', 'every_iteration'), ('--profiling-tool', 'internal')):
        assert command[command.index(key) + 1] == value
    report = json.loads((folder / 'unitest/result.json').read_text())
    assert report['status'] == 'passed' and report['case']['backend'] == 'memory_sentinel'
    assert report['case']['dtype'] == 'int32' and report['case']['elements_per_peer'] * 4 == size
    assert report['last_passed_checkpoint'] == 3 and len(report['checkpoints']) == 3
    assert report['worker'] == manifest['artifacts']['worker']['path']
    for rank in range(8):
        assert report['phases']['release'][str(rank)]['status'] == 'passed'
        library = Path(report['phases']['init'][str(rank)]['data']['loaded_libraries']['TileXRAllToAllMemSentinel'])
        assert library.resolve().is_relative_to(install.resolve())
    invocations = json.loads((folder / 'unitest/rank-0-captures.json').read_text())
    assert [item['iteration'] for item in invocations] == [1, 2, 3]
    assert len(list((folder / 'unitest/internal-captures').glob('*/rank-*.records.bin'))) == 24
    for invocation in invocations:
        records = [folder / 'unitest/internal-captures' / invocation['capture_uuid'] / f'rank-{r}.records.bin'
                   for r in range(8)]
        run = load_profile_run(Path(manifest['artifacts']['mapping']['path']), records)
        assert run.capture_id == invocation['capture_uuid'] and run.status == 'complete'
        assert run.dropped_record_count == 0 and run.overflowed_stream_count == 0
        lanes = [lane for launch in run.launches for lane in launch.lanes]
        assert {lane.stream_id for lane in lanes} == {(r << 16) | lane for r in range(8) for lane in range(8)}
        for lane in lanes:
            max_records = max(max_records, len(lane.records))
            assert len(lane.records) <= (44 if size > 32768 else 26)
        captures += 1
        files += len(records)
        lane_captures += len(lanes)
    # 第三轮的阶段结果必须与重新配对后的原始区间吻合。
    remote = [lane for lane in lanes if lane.core != 0]
    for name, value in point['stages'].items():
        durations = [sum(s.raw_end - s.raw_start for s in lane.samples if s.name == name) / 1000 for lane in remote]
        assert abs(statistics.median(durations) - value['nominal_us']['median']) < 1e-9
    rows.append({'label': label, 'peer_bytes': size,
                 'total': point['remote_total_nominal_us'],
                 'stages': {name: value['nominal_us']['median'] for name, value in point['stages'].items()},
                 'shares': {name: value['share']['median'] for name, value in point['stages'].items()},
                 'tiles': [{'tile': tile['tile'], 'bytes': tile['bytes'],
                            'send_bytes': tile.get('send_bytes', tile['bytes']),
                            'stages': {name: value['nominal_us']['median'] for name, value in tile.items() if isinstance(value, dict)}}
                           for tile in point['tiles']]})
print(json.dumps({'status': 'audited', 'revision': manifest['revision'], 'points': len(rows),
                  'captures_reparsed': captures, 'record_files': files, 'lane_captures': lane_captures,
                  'dropped': 0, 'max_records_per_lane': max_records, 'commands_sizes_hashes_verified': True,
                  'task_processes_remaining': len(active), 'rows': rows, 'npu_tests_started': False}))
