"""Render the EP64 BS4 DirectWriter trace and summarize per-AIV intervals."""
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import struct
from collections import defaultdict

BLOCKS = 48
WORLD = 64
CHUNKS = 4
CYCLES_PER_US = 1650
GATEWAY_MASK = (1 << 28) - 1
LOCAL = 12 << 28
FINAL = 13 << 28
INTER = (15 << 28) | (1 << 27)
INTER_MASK = (1 << 22) - 1
STAGE_NOTES = {
    'Gather': 'First ChunkSendBegin to last ChunkSendEnd, before the final Gather CQ drain. The self lane has no Gather sends.',
    'GatewayReduce': 'ReduceBegin to last GatewayReadyPublished, including dependency checks and writes.',
    'LocalReturn': 'First ReturnWaitBegin to ReturnDrainEnd, including waits, sends and CQ drain.',
    'InterServerSend': 'InterSendBegin to InterSendEnd, including waits, sends and CQ drain.',
    'FinalReduce': 'FinalProfileBegin to FinalProfileDrained on the AIVs with output tokens, including waits.',
}
MARKERS = {
    1: 'Begin', 2: 'End', 3: 'StageBegin', 4: 'StageReady', 5: 'WorkEnd', 6: 'SoSubmit',
    7: 'QuietBegin', 8: 'QuietEnd', 9: 'Batches', 10: 'Tokens', 11: 'Contributions',
    12: 'WqeBuildBegin', 13: 'WqeBuildEnd', 14: 'SingleWqeBegin', 15: 'SingleWqeEnd',
    16: 'SqSubmitBegin', 17: 'SqSubmitEnd', 18: 'ChunkSendBegin', 19: 'ChunkSendEnd',
    20: 'ReduceBegin', 21: 'FirstTokenReady', 22: 'TokenReady', 23: 'TokenReduced',
    24: 'PrefillLoadBegin', 25: 'PrefillLoadEnd', 26: 'PrefillPatchBegin', 27: 'PrefillPatchEnd',
    28: 'SqCopyBegin', 29: 'SqCopyEnd', 2047: 'FinalProfileDrained',
}
NAMES = {
    1: 'IntraQueue', 2: 'IntraWqn', 3: 'IntraChunk', 4: 'IntraBatch', 5: 'IntraDoorbell',
    6: 'IntraCq', 7: 'GatewayProbeBegin', 8: 'GatewayFlagReady', 9: 'GatewayReduceBegin',
    10: 'GatewayReduceEnd', 11: 'GatewayReadyPublished', 14: 'SenderGatewayReady',
}
RETURN = ('ReturnWaitBegin', 'ReturnGatewayReady', 'ReturnPayloadSubmitted', 'ReturnSelfCopyBegin',
          'ReturnSelfCopyDone', 'ReturnSelfReady', 'ReturnSqWaitBegin', 'ReturnSqWaitEnd',
          'ReturnDrainBegin', 'ReturnDrainEnd', 'ReturnBatchBytes', 'ReturnSelfBytes',
          'ReturnSelfRows', 'ReturnBuildBegin', 'ReturnBuildEnd')
FINAL_NAMES = ('FinalProfileBegin', 'FinalLocalReady', 'FinalOutputObserved')
FINAL_CHUNK = ('FinalWaitBegin', 'FinalWindowReady', 'FinalComputeBegin', 'FinalComputeSubmitted')
INTER_NAMES = ('InterSendBegin', 'InterSendEnd', 'InterReadyWaitBegin', 'InterReadyWaitEnd',
               'InterFlushBegin', 'InterFlushEnd', 'InterWqeBuildBegin', 'InterWqeBuildEnd',
               'InterSqCopyBegin', 'InterSqCopyEnd', 'InterDoorbellsBegin', 'InterDoorbellsEnd',
               'InterSoBegin', 'InterSoEnd', 'InterSqWaitBegin', 'InterSqWaitEnd', 'InterDrainBegin',
               'InterDrainEnd', 'InterQueue', 'InterBatch', 'InterDoorbell', 'InterCqePeer', 'InterCqe')


def marker(event):
    if event in MARKERS:
        return MARKERS[event], {}
    if 2048 <= event < 2048 + CHUNKS * 4:
        chunk, subtype = divmod(event - 2048, 4)
        return FINAL_CHUNK[subtype], {'chunk': chunk}
    if 4096 <= event < 4096 + CHUNKS * 2:
        chunk, submitted = divmod(event - 4096, 2)
        return ('SendChunkSubmitted' if submitted else 'SendChunkReady'), {'chunk': chunk}
    family = event >> 28
    payload = event & GATEWAY_MASK
    if family == 12:
        subtype = (event >> 24) & 15
        if subtype < len(RETURN):
            return RETURN[subtype], {'payload': payload & ((1 << 24) - 1)}
    if family == 13:
        subtype = (event >> 24) & 15
        if subtype < len(FINAL_NAMES):
            return FINAL_NAMES[subtype], {'chunk': event & ((1 << 24) - 1)}
    if event & INTER == INTER:
        subtype = (event >> 22) & 31
        if subtype < len(INTER_NAMES):
            return INTER_NAMES[subtype], {'payload': event & INTER_MASK}
    if 7 <= family <= 11:
        return NAMES[family], {'group': payload >> 20, 'chunk': payload & ((1 << 20) - 1)}
    return NAMES.get(family, f'Marker {event}'), {'payload': payload}


def records(image, missing_states):
    descriptor = struct.unpack_from('<8I7Q', image)
    base = descriptor[8] - 128
    times, events, counts, drops, states = (pointer - base for pointer in descriptor[8:13])
    for aiv in range(BLOCKS):
        state_offset = aiv * PROFILE_STATE_STRIDE * 4
        count, drop, state = (struct.unpack_from('<I', image, address + state_offset)[0]
                              for address in (counts, drops, states))
        assert 0 < count <= PROFILE_CAPACITY and drop == 0 and (state == 2 or aiv in missing_states), (
            aiv, state, count, drop)
        first = aiv * PROFILE_CAPACITY
        ids = struct.unpack_from(f'<{count}I', image, events + first * 4)
        ticks = struct.unpack_from(f'<{count}Q', image, times + first * 8)
        assert all(ticks) and all(ids)
        yield aiv, sorted(zip(ticks, ids))


def paired(lane, start, end, by_payload=False):
    pending = defaultdict(list)
    result = []
    for tick, event in lane:
        name, detail = marker(event)
        key = tuple(detail.items()) if by_payload else ()
        if name == start:
            pending[key].append((tick, event, detail))
        elif name == end:
            assert pending[key], (start, end, key, 'no begin')
            began, first, tags = pending[key].pop(0)
            result.append((began, tick, first, event, tags))
    assert not any(pending.values()), (start, end, 'no end')
    return result


def envelope(tags, start, end):
    assert tags[start] and tags[end], (start, end, len(tags[start]), len(tags[end]))
    begin = tags[start][0]
    finish = tags[end][-1]
    assert begin[0] <= finish[0], (start, end)
    return begin[0], finish[0], begin[1], finish[1], {}


def lane_intervals(rank, aiv, lane):
    tags = defaultdict(list)
    for tick, event in lane:
        tags[marker(event)[0]].append((tick, event))
    result = []
    if aiv < 8:
        result.append(('LocalReturn', envelope(tags, 'ReturnWaitBegin', 'ReturnDrainEnd')))
        chunks = paired(lane, 'ChunkSendBegin', 'ChunkSendEnd')
        expected_chunks = 0 if aiv == rank % 8 else CHUNKS
        assert len(chunks) == expected_chunks, (rank, aiv, len(chunks), expected_chunks)
        if chunks:
            result.append(('Gather', envelope(tags, 'ChunkSendBegin', 'ChunkSendEnd')))
        for chunk, (start, end, first, last, _) in enumerate(chunks):
            result.append(('Gather chunk', (start, end, first, last, {'chunk': chunk})))
        result.extend(('LocalReturn wait for GatewayReduce', interval) for interval in
                      paired(lane, 'ReturnWaitBegin', 'ReturnGatewayReady', by_payload=True))
    elif aiv < 24:
        result.append(('InterServerSend', envelope(tags, 'InterSendBegin', 'InterSendEnd')))
        result.append(('InterServerSend CQ drain', envelope(tags, 'InterDrainBegin', 'InterDrainEnd')))
    elif aiv < 32:
        result.append(('GatewayReduce', envelope(tags, 'ReduceBegin', 'GatewayReadyPublished')))
        result.extend(('GatewayReduce compute', interval) for interval in
                      paired(lane, 'GatewayReduceBegin', 'GatewayReduceEnd', by_payload=True))
    elif tags['FinalComputeBegin']:
        result.append(('FinalReduce', envelope(tags, 'FinalProfileBegin', 'FinalProfileDrained')))
        result.extend(('FinalReduce wait', interval) for interval in
                      paired(lane, 'FinalWaitBegin', 'FinalWindowReady', by_payload=True))
        result.extend(('FinalReduce compute', interval) for interval in
                      paired(lane, 'FinalComputeBegin', 'FinalComputeSubmitted', by_payload=True))
    return result


def to_us(cycles):
    return round(cycles / CYCLES_PER_US, 6)


def statistics(samples, origin):
    ordered = sorted(samples, key=lambda row: row[1]-row[0])
    slowest = ordered[-1]
    lengths = [finish - start for start, finish, *_ in ordered]
    first = min(start for start, *_ in ordered)
    last = max(finish for _, finish, *_ in ordered)
    return dict(samples=len(ordered), median_us=to_us(median(lengths)),
                p95_us=to_us(lengths[math.ceil(len(lengths)*0.95)-1]), max_us=to_us(lengths[-1]),
                max_rank=slowest[2], max_aiv=slowest[3],
                first_us=to_us(first-origin), last_us=to_us(last-origin))


def render_profile(case, revision, digest):
    result = json.loads((case/'unified-result.json').read_text())
    assert (result['revision'], result['kernel_sha256'], result['status'], result['profiling']) == (
        revision, digest, 'sst_and_checker_passed', True)
    layout = json.loads((case/'export-layout.json').read_text())['ranks']
    assert len(layout) == WORLD and {row['rank'] for row in layout} == set(range(WORLD))
    lanes, stage_samples = [], defaultdict(list)
    missing, sectors = 0, 0
    for row in layout:
        rank = row['rank']
        region = dict(row['exports']['profile'])
        region['addr'] -= row['sys_va_base_addr']
        image, count, missing_states = decode_sparse_profile(case/'bin', rank, region, BLOCKS)
        sectors += count
        missing += len(missing_states)
        for aiv, lane in records(image, missing_states):
            try:
                slices = lane_intervals(rank, aiv, lane)
            except AssertionError as error:
                raise AssertionError((rank, aiv, error.args[0] if error.args else 'missing markers')) from error
            lanes.append((rank, aiv, lane, slices))
            for name, (start, end, first, last, detail) in slices:
                stage_samples[name].append((start, end, rank, aiv, first, last, detail))
    assert len(lanes) == WORLD * BLOCKS
    sample_counts = {name: len(stage_samples[name]) for name in STAGE_NOTES}
    assert sample_counts == {
        'Gather': 448, 'GatewayReduce': 512, 'LocalReturn': 512, 'InterServerSend': 1024, 'FinalReduce': 64}, (
            'stage sample counts', sample_counts)
    origin = min(lane[0][0] for _, _, lane, _ in lanes)
    output = case/'profile-export'
    output.mkdir(exist_ok=True)
    trace = []
    for rank in range(WORLD):
        trace.append(dict(name='process_name', ph='M', pid=rank, tid=0, args={'name': f'Rank {rank:02d}'}))
    for rank, aiv, lane, slices in lanes:
        role = ('Gather + LocalReturn' if aiv < 8 else 'InterServerSend' if aiv < 24 else
                'GatewayReduce' if aiv < 32 else 'FinalReduce')
        trace.append(dict(name='thread_name', ph='M', pid=rank, tid=aiv, args={'name': f'AIV {aiv:02d} {role}'}))
        for tick, event in lane:
            name, detail = marker(event)
            trace.append(dict(name=name, ph='i', s='t', cat='TileXR marker', pid=rank, tid=aiv,
                              ts=to_us(tick-origin), args={'marker_id': event, 'cycle': tick, **detail}))
        for name, (start, end, first, last, detail) in slices:
            trace.append(dict(name=name, ph='X', cat='TileXR stage', pid=rank, tid=aiv, ts=to_us(start-origin),
                              dur=to_us(end-start), args={'begin_marker': first, 'end_marker': last, **detail}))
    summary = dict(revision=revision, kernel_sha256=digest, simulation_us=result['sim_us'],
                   sst_wall_seconds=result['sst_wall_seconds'], runner_wall_seconds=result['runner_wall_seconds'],
                   clock_cycles_per_us=CYCLES_PER_US, origin_cycle=origin, streams=len(lanes),
                   raw_markers=sum(len(lane) for _, _, lane, _ in lanes),
                   slices=sum(len(slices) for _, _, _, slices in lanes),
                   observed_profile_sectors=sectors, missing_state_words=missing,
                   stages={name: statistics(samples, origin) for name, samples in stage_samples.items()})
    (output/'perfetto_trace.with-markers.json').write_text(json.dumps({'traceEvents': trace}, separators=(',', ':')))
    (output/'profile-summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    with (output/'per-aiv-us.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(('stage', 'rank', 'aiv', 'begin_us', 'end_us', 'duration_us', 'begin_marker', 'end_marker', 'chunk'))
        for name, samples in stage_samples.items():
            for start, end, rank, aiv, first, last, detail in samples:
                writer.writerow((name, rank, aiv, to_us(start-origin), to_us(end-origin), to_us(end-start),
                                 first, last, detail.get('chunk', '')))
    report = ['# EP64 BS4 H128 FP32 SST profiling', '', f'TileXR revision `{revision}`.',
              f'SST simulation time {result["sim_us"]} µs. SST wall time {result["sst_wall_seconds"]} s.',
              '', 'Each row summarizes per-AIV marker durations. SST marker conversion uses 1650 cycles/µs.',
              'Stage intervals can overlap. Times in the trace are relative to its earliest marker.', '',
              '| Stage | Samples | Median (µs) | P95 (µs) | Maximum (µs) |',
              '|---|---:|---:|---:|---:|']
    for name, stats in summary['stages'].items():
        report.append(f'| {name} | {stats["samples"]} | {stats["median_us"]:.3f} | '
                      f'{stats["p95_us"]:.3f} | {stats["max_us"]:.3f} |')
    report += ['', *(f'- {name} covers {note}' for name, note in STAGE_NOTES.items()), '',
               'Raw numeric marker IDs are recorded in Perfetto event arguments and the CSV.']
    (output/'stage-report.md').write_text('\n'.join(report)+'\n')
    names = ('perfetto_trace.with-markers.json','profile-summary.json','per-aiv-us.csv','stage-report.md')
    summary['sha256'] = {name: hashlib.sha256((output/name).read_bytes()).hexdigest() for name in names}
    return summary
