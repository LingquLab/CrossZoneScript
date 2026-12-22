#!/usr/bin/env python3
"""独立 rr32 分阶段执行器：空闲门禁、失败停止、原始 Sample 复核及证据归档。"""
import collections
import datetime
import fcntl
import hashlib
import json
import math
import pathlib
import re
import socket
import statistics
import struct
import subprocess
import sys
import time

P = pathlib.Path(__file__).resolve().parent
HOSTNAME = 'notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
SAMPLE = struct.Struct('<4Q8I')
FIELDS = 'start end filled drain status begin count worker posted retired peak reserved'.split()
METRICS = ('GB_s', 'Mpps', 'SQE_s', 'steady_ms', 'prewarm_ms', 'warm_event_ms',
           'bench_event_ms', 'inclusive_event_ms', 'software_overlap_ms')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + '\n')


def inventory(text, rc):
    """只从同次完整快照识别明确空闲；缺失设备、错误返回或未知格式均不放行。"""
    detected = set()
    processes = {i: [] for i in range(8)}
    memory = {i: None for i in range(8)}
    active = None
    for line in text.splitlines():
        if 'Process id' in line:
            active = None
        device = re.match(r'^\|\s*(\d+)\s*\|\s*Ascend', line)
        if device:
            active = int(device.group(1))
            detected.add(active)
        if active in memory and line.startswith('|'):
            pairs = re.findall(r'(\d+)\s*/\s*(\d+)', line)
            if pairs and int(pairs[-1][1]) > 0:
                memory[active] = dict(used_MB=int(pairs[-1][0]), total_MB=int(pairs[-1][1]))
        proc = re.match(r'^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([^|]+)\|\s*([0-9.]+)\s*\|', line)
        if proc and int(proc.group(1)) in processes:
            processes[int(proc.group(1))].append(dict(pid=int(proc.group(2)),
                name=proc.group(3).strip(), memory_MB=float(proc.group(4))))
    explicit = {int(m.group(1)) for m in re.finditer(r'No running processes found in NPU\s+(\d+)\s', text)}
    cards = []
    for i in range(8):
        known = rc == 0 and i in detected and 'Process id' in text
        state = 'busy' if known and processes[i] else (
                'idle' if known and i in explicit else 'indeterminate')
        cards.append(dict(device=i, state=state, processes=processes[i],
            process_memory_total_MB=sum(x['memory_MB'] for x in processes[i]), hbm=memory[i],
            explicit_no_running_processes=i in explicit))
    return dict(cards=cards, idle_devices=[x['device'] for x in cards if x['state'] == 'idle'],
                indeterminate_devices=[x['device'] for x in cards if x['state'] == 'indeterminate'],
                selected_device=1, selected_state=cards[1]['state'])


def provenance():
    values = json.loads((P / 'execution-provenance.json').read_text())
    for name, sha in values['files'].items():
        assert digest(P / name) == sha, 'Source or artifact changed: ' + name
    for name, sha in values['external_inputs'].items():
        assert digest(pathlib.Path(name)) == sha, 'External input changed: ' + name
    return values


def samples(tag, phase, n):
    raw = (P / (tag + '.' + phase + '.raw')).read_bytes()
    assert len(raw) == 32 * SAMPLE.size
    rows = [dict(zip(FIELDS, SAMPLE.unpack_from(raw, i * SAMPLE.size))) for i in range(32)]
    saved = json.loads((P / (tag + '.' + phase + '.samples.json')).read_text())
    assert saved['active_workers'] == n and saved['samples'] == rows
    assert raw[n * SAMPLE.size:] == b'\xff' * ((32 - n) * SAMPLE.size)
    active = rows[:n]
    for i, s in enumerate(active):
        assert s['status'] == s['reserved'] == 0 and s['worker'] == i
        assert s['count'] == 32 // n and s['begin'] == i * (32 // n)
        assert 0 < s['start'] < s['end']
        if phase == 'warm':
            assert all(s[k] == 0 for k in ('filled', 'drain', 'posted', 'retired', 'peak'))
        else:
            assert s['posted'] == s['retired'] == s['count'] * 13
            assert s['peak'] == s['count'] * 2
            assert s['start'] <= s['filled'] < s['drain'] <= s['end']
    if phase == 'main':
        assert min(s['drain'] for s in active) > max(s['filled'] for s in active)
    return active


def validate(tag, warm, main, rep):
    receipt = json.loads((P / (tag + '.exit.json')).read_text())
    assert receipt['exit_code'] == 0
    a = json.loads((P / (tag + '.result.json')).read_text())
    expected = dict(total_requests=51200, channels=32, requests_per_channel=1600,
                    bytes=512, stride=4096, batch_total_sqes=128, window=2,
                    warm_workers=warm, main_workers=main, device=1,
                    expected_total_sqes=51616, expected_doorbells=416,
                    sample_bytes=64, sample_slots_each=32, request_array_bytes=1228800)
    assert all(a[k] == v for k, v in expected.items())
    for k in ('correct', 'outputs_separately_prefilled_ff', 'warm_gate_passed_before_main',
              'queues_correct', 'inactive_samples_unchanged', 'request_array_unchanged',
              'source_unchanged', 'workspace_contract_correct', 'full_payload_and_guards_correct',
              'physical_inflight_not_measured'):
        assert a[k] is True, k
    assert a['mismatches'] == 0 and a['vector_cores'] >= max(warm, main)
    assert a['vector_core_limit'] >= max(warm, main)
    w = samples(tag, 'warm', warm)
    m = samples(tag, 'main', main)
    ticks = max(s['end'] for s in m) - min(s['start'] for s in m)
    warmticks = max(s['end'] for s in w) - min(s['start'] for s in w)
    overlap = min(s['drain'] for s in m) - max(s['filled'] for s in m)
    assert a['global_ticks'] == ticks and a['prewarm_ticks'] == warmticks
    assert a['software_filled_to_first_drain_overlap_ticks'] == overlap > 0
    assert a['software_peak_per_worker'] == 64 // main
    sec = ticks * a['ns_per_tick_empirical'] / 1e9
    assert math.isclose(a['steady_ms'], sec * 1000, rel_tol=1e-10)
    assert math.isclose(a['GB_s'], 51200 * 512 / sec / 1e9, rel_tol=1e-10)
    assert math.isclose(a['Mpps'], 51200 / sec / 1e6, rel_tol=1e-10)
    q = json.loads((P / (tag + '.queues.json')).read_text())
    assert len(q) == 32
    for i, z in enumerate(q):
        assert z['channel'] == i and z['depth'] > 256 and z['outstanding'] == 0
        assert z['final_head'] == z['final_tail'] == (z['initial_tail'] + 1613) % z['depth']
        assert z['final_task_id'] == (z['initial_task_id'] + 1613) & 65535
        gen = z['initial_generation']
        for _ in range(13):
            gen = (gen + 1) & 0xffffffff
            if not gen:
                gen = 1
        assert z['final_generation'] == gen
    command = json.loads((P / (tag + '.command.json')).read_text())
    assert command['execution_files'] == provenance()['files']
    a.update(case=tag, repetition=rep, warm_samples=w, main_samples=m, queues=q,
             sample_time_unit='raw SYS_CNT ticks; conversion empirical, not independently qualified')
    suffixes = ('warm.raw', 'main.raw', 'warm.samples.json', 'main.samples.json',
                'before.workspace.raw', 'afterwarm.workspace.raw', 'aftermain.workspace.raw',
                'queues.json', 'result.json', 'command.json', 'exit.json', 'log', 'before-npu.log')
    a['evidence_sha256'] = {tag + '.' + s: digest(P / (tag + '.' + s)) for s in suffixes}
    write(P / (tag + '.validated.json'), a)
    return a


def execute(stage):
    assert socket.gethostname() == HOSTNAME
    assert stage in ('C1', 'C2')
    lock = (P / 'run.lock').open('a+')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    proof = provenance()
    configs = [(1, n) for n in (4, 8, 16, 32)] if stage == 'C1' else [(n, 32) for n in (1, 2, 4, 8, 32)]
    if stage == 'C2':
        assert json.loads((P / 'C1_RESULTS.json').read_text())['complete']
    results = []
    for rep in (1, 2):
        for warm, main in configs:
            tag = 'warm%d-main%d-rep%d' % (warm, main, rep)
            receipt = P / (tag + '.exit.json')
            if receipt.exists():
                a = validate(tag, warm, main, rep)
                results.append(a)
                print(json.dumps({'reused_same_binary_case': tag}), flush=True)
                continue
            assert not (P / (tag + '.command.json')).exists(), 'Unknown previous effects: inspect before replay'
            provenance()
            query_start = time.time()
            probe = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=20)
            (P / (tag + '.before-npu.log')).write_text(probe.stdout + probe.stderr)
            gate = inventory(probe.stdout, probe.returncode)
            stamp = time.time_ns()
            snapshot = 'gate-%d' % stamp
            (P / (snapshot + '.stdout.log')).write_text(probe.stdout)
            (P / (snapshot + '.stderr.log')).write_text(probe.stderr)
            gate.update(query_started_epoch=query_start, query_completed_epoch=time.time(),
                local_time=datetime.datetime.now().astimezone().isoformat(), probe_exit_rc=probe.returncode,
                pending_case=tag, stage=stage, stdout_file=snapshot + '.stdout.log',
                stderr_file=snapshot + '.stderr.log', stdout_sha256=digest(P / (snapshot + '.stdout.log')),
                stderr_sha256=digest(P / (snapshot + '.stderr.log')))
            write(P / (snapshot + '.json'), gate)
            print(json.dumps({'gate_inventory': gate}, ensure_ascii=True), flush=True)
            if gate['selected_state'] != 'idle':
                state = dict(state='WAITING_BUSY_OR_INDETERMINATE', stage=stage, pending_case=tag,
                             last_check_epoch=time.time(), next_check_epoch=time.time() + 300,
                             completed_validated_cases=len(list(P.glob('*.validated.json'))),
                             no_bench_launched_for_pending_case=True, latest_gate_snapshot=snapshot + '.json',
                             idle_devices=gate['idle_devices'], indeterminate_devices=gate['indeterminate_devices'])
                write(P / 'wait-state.json', state)
                print(json.dumps(state), flush=True)
                return
            cmd = [str(P / 'host'), str(P / 'kernel.bin'), str(warm), str(main), str(P / tag)]
            write(P / (tag + '.command.json'), dict(argv=cmd, stage=stage, execution_files=proof['files']))
            with (P / (tag + '.log')).open('w') as log:
                try:
                    r = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=240)
                    rc = r.returncode
                except subprocess.TimeoutExpired:
                    rc = 124
            write(receipt, dict(exit_code=rc, finished_epoch=time.time()))
            if rc:
                tail = (P / (tag + '.log')).read_text(errors='replace').splitlines()[-8:]
                failure = dict(stage=stage, case=tag, exit_code=rc, bounded_log_tail=tail,
                               later_cases_stopped=True)
                write(P / (stage + '_FAILED.json'), failure)
                print(json.dumps(failure, ensure_ascii=True), flush=True)
                raise RuntimeError('Failed case: ' + tag)
            a = validate(tag, warm, main, rep)
            results.append(a)
            print(json.dumps({k: a[k] for k in ('case', 'correct', 'warm_workers', 'main_workers',
                  'GB_s', 'Mpps', 'steady_ms', 'prewarm_ms', 'warm_event_ms', 'inclusive_event_ms',
                  'software_overlap_ms', 'software_peak_per_worker')}), flush=True)
    groups = []
    for warm, main in configs:
        a = [r for r in results if r['warm_workers'] == warm and r['main_workers'] == main]
        assert len(a) == 2
        g = dict(warm_workers=warm, main_workers=main, repetitions=2, all_correct=True)
        for k in METRICS:
            vals = [x[k] for x in a]
            g[k] = dict(median=statistics.median(vals), min=min(vals), max=max(vals))
        groups.append(g)
    report = dict(stage=stage, complete=True, groups=groups, cases=results,
                  workload=json.loads((P / 'PLAN.json').read_text()),
                  notes=['软件交集是全核窗口填充后到首队列排空的共同区间，不是物理瞬时在途数。',
                         '全局耗时采用max(end)-min(start)，SYS_CNT换算系数为沿用的经验值。',
                         '含预热事件包括Host预热门禁与主核之间的同步和检查间隔。',
                         'SQE及门铃数量由契约推导并交叉校验队列收尾，不是硬件计数。'])
    write(P / (stage + '_RESULTS.json'), report)
    text = ['# rr32 ' + stage + ' 实验结果', '', '每配置两轮；只比较同环境、同二进制、总51200包和512B数据。', '',
            '| 预热AIV | 主AIV | GB/s中位数[min,max] | Mpps中位数 | 稳态ms中位数 | 预热ms中位数 |',
            '|---:|---:|---:|---:|---:|---:|']
    for g in groups:
        v = g['GB_s']
        text.append('| %d | %d | %.6f[%.6f,%.6f] | %.6f | %.6f | %.6f |' %
                    (g['warm_workers'], g['main_workers'], v['median'], v['min'], v['max'],
                     g['Mpps']['median'], g['steady_ms']['median'], g['prewarm_ms']['median']))
    text += ['', *report['notes'], '', '完整逐核Sample、队列状态、运行命令和证据哈希见同名JSON及每用例原始文件。',
             '', '经验：改变总工作量必须同时更新Host分配、请求索引、末批和队列收尾，禁止混用旧版结果。',
             '经验：检查window填充到首队列排空的全核交集；仅有调用时间重叠不足以证明全部通道参与流水。']
    (P / (stage + '_RESULTS.md')).write_text('\n'.join(text) + '\n')
    paths = [P / (stage + '_RESULTS.' + s) for s in ('md', 'json')]
    print(json.dumps(dict(stage_complete=stage, groups=groups,
                         archive_sha256={str(x): digest(x) for x in paths})), flush=True)


if __name__ == '__main__':
    try:
        execute(sys.argv[1])
    except Exception as e:
        print(json.dumps({'state': 'STOP_FAILURE', 'error': type(e).__name__ + ': ' + str(e)}, ensure_ascii=True), flush=True)
        sys.exit(1)
