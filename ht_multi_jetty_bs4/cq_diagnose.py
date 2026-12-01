"""Match the 5aa7882e BS4 run's retained BA events to its queues and ready slots."""
from collections import Counter, defaultdict
import json
import re

WORLD, LOCAL, CHUNKS, ROW = 64, 8, 4, 512
GM, RING = 0x2000000000, 16384 * 64
SQ, CQ, DB = 0x1900000000, 0x1A00000000, 0x1C00000000
FULLMESH = (16, 36, 17, 37, 18, 38, 19, 39)
EVENT_ARGS = re.compile(rb'\{[^{}]*"oriAddr_"[^{}]*\}')
STAGES = ('gather', 'local_return', 'cross_return')


def number(value):
    return int(value, 0) if isinstance(value, str) else int(value)


def entries_for(rank, layout):
    """Project the pinned route, Natural owner order, and physical-chunk SOs."""
    server = rank // LOCAL
    queues = defaultdict(list)
    for peer, target in enumerate(layout):
        if peer == rank:
            continue
        offsets = target['offset_map']
        base = target['workspace']
        local_peer = peer % LOCAL
        returned = base + offsets['returned']
        if peer // LOCAL == server:
            queue = (peer, FULLMESH[local_peer])
            for chunk in range(CHUNKS):
                queues[queue].extend((
                    ('gather', chunk, 'payload', base + offsets['gather'] + (rank % LOCAL * CHUNKS + chunk) * ROW),
                    ('gather', chunk, 'SO', base + offsets['gather_ready'] + (chunk * LOCAL + rank % LOCAL) * ROW),
                ))
            for chunk in range(CHUNKS):
                if local_peer == (rank + 1) % LOCAL and chunk % 2:
                    queues[queue].append(('local_return', chunk, 'payload', returned + (chunk * LOCAL + server) * ROW))
                queues[queue].append(('local_return', chunk, 'SO',
                                      base + offsets['local_ready'] + rank % LOCAL * ROW + chunk * 8))
            continue
        ordinal = peer if peer < server * LOCAL else peer - LOCAL
        owner = ordinal % 16
        for chunk in range(CHUNKS):
            for lane in range(2):
                queue = (peer, owner + lane * 20)
                if peer == rank ^ LOCAL and lane == int(chunk == 3):
                    queues[queue].append(('cross_return', chunk, 'payload', returned + (chunk * LOCAL + server) * ROW))
                slot = (rank * CHUNKS + chunk) * 2 + lane
                queues[queue].append(('cross_return', chunk, 'SO', base + offsets['completed'] + slot * ROW))
    return queues


def audit(case, kernel_sha='0556fba34ee09e3dcbc99be267f718d0bd895f75821539c0763949b675591c20'):
    run = json.loads((case / 'unified-result.json').read_text())
    assert (run['revision'], run['kernel_sha256'], run['tokens'], run['chunks'], run['send_policy']) == (
        '5aa7882e652e8299d2c59a95cd18ae4f7139721a',
        kernel_sha, 4, 4, 'Natural')
    layout = json.loads((case / 'fixture-data/trace-offsets.json').read_text())
    assert len(layout) == WORLD
    rank_queues = [entries_for(rank, layout) for rank in range(WORLD)]
    target_addresses = {entry[3] for queues in rank_queues for entries in queues.values() for entry in entries}
    gateway_ready, self_ready, status_slots = {}, {}, {}
    for rank, item in enumerate(layout):
        base, offsets = item['workspace'], item['offset_map']
        for chunk in range(CHUNKS):
            for worker in range(8):
                gateway_ready[base + offsets['ready'] + worker*ROW + chunk*8] = (rank, chunk)
            self_ready[base + offsets['local_ready'] + rank % LOCAL * ROW + chunk*8] = (rank, chunk)
        for phase, start, count, stride in (('gather_return', 0, 8, 4), ('gateway', 96, 8, 4),
                                           ('local_return', 256, 8, 32), ('cross_return', 512, 16, 32),
                                           ('final', 1024, 16, 32)):
            for worker in range(count):
                status_slots[base + offsets['status'] + start + worker * stride] = phase

    cq, cq_data, fetch, bells = (defaultdict(set), defaultdict(set), defaultdict(set), Counter())
    rr, received, done_writes = set(), set(), set()
    trace_hosts = []
    clipped, crossings, crossing_examples = [], Counter(), []
    root = case / 'OUTPUT/stat_trace'
    for rank, queues in enumerate(rank_queues):
        path = root / f'Host{rank}_ba_layer_trace.json'
        if not path.is_file():
            continue
        trace_hosts.append(rank)
        with path.open('rb') as f:
            data = f.read(96 * 1024 * 1024)
            if f.read(1):
                clipped.append(rank)
        doorbells = {DB + physical // 20 * 0x100000000 + (peer * 20 + physical % 20) * 64: (peer, physical)
                     for peer, physical in queues}
        for match in EVENT_ARGS.finditer(data):
            raw = match[0]
            if not any(marker in raw for marker in (b'"RD_REQ"', b'"WR_REQ"', b'"WR_DATA"')):
                continue
            event = json.loads(raw)
            kind = event.get('busPayloadType_')
            address = number(event['oriAddr_'])
            host, local = divmod(address, GM)
            if kind == 'WR_DATA' and host == rank and address in target_addresses:
                received.add(address)
            if kind == 'WR_REQ' and host == rank:
                if address in gateway_ready or address in self_ready:
                    rr.add(address)
                if address in status_slots:
                    done_writes.add(address)
            if kind == 'WR_REQ' and local in doorbells:
                bells[(rank, *doorbells[local])] += 1
            if host != rank:
                continue
            if kind == 'RD_REQ':
                ring, offset = divmod(local - SQ, RING)
                peer, physical = divmod(ring, 40)
                if (peer, physical) in queues:
                    size = number(event.get('size_', 64)) or 64
                    fetch[rank, peer, physical].update(range(offset//64, (offset + size - 1)//64 + 1))
                    if offset % ROW + size > ROW:
                        stage = queues[peer, physical][offset//64][0] if offset//64 < len(queues[peer, physical]) else 'unexpected'
                        crossings[stage] += 1
                        if len(crossing_examples) < 10:
                            crossing_examples.append([rank, peer, physical, stage, offset//64, size])
            elif kind in ('WR_REQ', 'WR_DATA'):
                ring, offset = divmod(local - CQ, RING)
                if 0 <= ring < WORLD*40:
                    peer, physical = divmod(ring, 40)
                    (cq if kind == 'WR_REQ' else cq_data)[rank, peer, physical].add(offset//64)

    totals = {name: Counter() for name in STAGES}
    by_chunk, missing_reasons, samples = defaultdict(Counter), defaultdict(Counter), defaultdict(list)
    missing_dest, unexpected = defaultdict(Counter), Counter()
    inspected = set(trace_hosts) - set(clipped)
    for rank in inspected:
        for (peer, physical), entries in rank_queues[rank].items():
            key = rank, peer, physical
            slots = cq.get(key, set())
            for slot, (phase, chunk, kind, target) in enumerate(entries):
                total = totals[phase]
                total['expected'] += 1
                by_chunk[phase][f'{chunk}_expected'] += 1
                arrive = target in received if peer in inspected else None
                seen = slot in slots
                total['cq_wr_req'] += seen
                total['cq_wr_data'] += slot in cq_data.get(key, ())
                total['receiver_wr_data'] += arrive is True
                by_chunk[phase][f'{chunk}_cq'] += seen
                by_chunk[phase][f'{chunk}_receiver_wr_data'] += arrive is True
                if seen:
                    continue
                fetched = slot in fetch.get(key, ())
                rung = bool(bells[key])
                missing_reasons[phase][f'{kind}|doorbell={int(rung)}|fetch={int(fetched)}|destination={arrive}'] += 1
                missing_dest[phase][peer] += 1
                label = phase, kind
                if len(samples[label]) < 5:
                    samples[label].append(dict(sender=rank, peer=peer, physical_slot=physical, cq_slot=slot,
                                               chunk=chunk, doorbells=bells[key], sq_fetched=fetched,
                                               cq_write_data=slot in cq_data.get(key, ()), destination_wr_data=arrive,
                                               nearby_cq=sorted(slots)[:16], fetched_slots=sorted(fetch.get(key, ()))[:16]))
            unexpected['extra_slots_on_expected_qp'] += sum(slot >= len(entries) for slot in slots)
    for rank, peer, physical in cq:
        if rank in inspected and (peer, physical) not in rank_queues[rank]:
            unexpected['slots_on_other_qps'] += len(cq[rank, peer, physical])
    status_summary = Counter(status_slots[address] for address in done_writes)
    inventory = dict(ba=len(trace_hosts), dl=len(list(root.glob('Host*_dl_layer_trace.json'))),
                     inspected=len(inspected), clipped=clipped, terminal_dumps=len(list((case/'bin').glob('*raw*'))))
    ready_seen = Counter(chunk for addr, (rank, chunk) in gateway_ready.items() if addr in rr)
    self_seen = Counter(chunk for addr, (rank, chunk) in self_ready.items() if addr in rr)
    return dict(inventory=inventory, cq=totals, by_chunk=by_chunk, missing_patterns=missing_reasons,
                missing_examples={'/'.join(key): rows for key, rows in samples.items()},
                missing_destinations={p: c.most_common(8) for p,c in missing_dest.items()},
                unexpected=unexpected, sq_fetch_crossing_512b=crossings, crossing_examples=crossing_examples,
                gateway_ready_write_req=ready_seen, self_ready_write_req=self_seen, status_write_req=status_summary,
                sim_log_cqe=run['cqe'])
