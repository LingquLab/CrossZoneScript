# Copyright (c) 2026 TileXR Project.
"""Relate incomplete intra-server lanes to their queue state in the saved snapshot."""

from collections import Counter
import re
import struct
import sys

case = Path(sys.argv[1])
layout = json.loads((case / 'export-layout.json').read_text())
decoder = json.loads((case / 'sst-environment.json').read_text())['decoder_library']
report = json.loads((case / 'phase-result.json').read_text())
assert report['diagnostic_only'] and report['status'] == 'diagnostic_snapshot'
assert report['world'] == 64 and len(layout['ranks']) == 64


def read_export(row, name, offset, size):
    segment = row['exports'][name]
    address = segment['addr'] - row['sys_va_base_addr'] + offset
    paths = [case / 'bin' / f"david_{row['rank']}_die{die}_{name}.bin" for die in (1, 2)]
    return read_die_stripe(paths, address, size, decoder)


lanes = []
for row in layout['ranks']:
    rank = row['rank']
    intra = struct.unpack('<8I', read_export(row, 'status', 0, 32))
    for lane, value in enumerate(intra):
        if value == 0:
            continue
        peer = rank // 8 * 8 + lane
        result = {'rank': rank, 'lane': lane, 'peer': peer, 'intra_status': value,
                  'return_status': struct.unpack('<I', read_export(row, 'status', 512 + lane * 32, 4))[0]}
        if rank != peer:
            port0_die = int(rank % 8 < 4)
            die = port0_die if lane % 2 == 0 else 1 - port0_die
            slot = die * 20 + 16 + lane // 2
            flat = peer * 40 + slot
            result.update(slot=slot, wqn=rank * 64 * 40 + flat)
            for name in ('sq_head', 'sq_tail', 'cq_tail'):
                result[name] = struct.unpack('<I', read_export(row, name, flat * 64, 4))[0]
        lanes.append(result)

patterns = ('ba_layer_trace', 'ta_layer_trace', 'instruction_trace', 'stat_trace')
trace_counts = Counter()
ba_traces = {}
for path in case.rglob('*'):
    if path.is_file():
        for pattern in patterns:
            if pattern in path.name:
                trace_counts[pattern] += 1
        match = re.fullmatch(r'Host(\d+)_ba_layer_trace.json', path.name)
        if match:
            ba_traces[int(match[1])] = path


def event_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict) and isinstance(value.get('traceEvents'), list):
        return value['traceEvents']
    return []


def clean_label(value):
    if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9 ._/-]{1,64}', value):
        return value
    return ''


def address_word(value):
    if type(value) is int:
        return value
    if isinstance(value, str):
        try:
            return int(value, 16 if value.lower().startswith('0x') else 10)
        except ValueError:
            pass
    return None


def trace_for(lane):
    path = ba_traces[lane['rank']]
    size = path.stat().st_size
    if size > 64 * 1024 * 1024:
        return {'bytes': size, 'skipped': True}
    try:
        doc = json.loads(path.read_text())
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {'bytes': size, 'json_complete': False}
    events = event_list(doc)
    matches = Counter()
    names = Counter()
    fields_seen = Counter()
    address_hits = Counter()
    cq_offset = 0x1A00000000 + (lane['peer'] * 40 + lane['slot']) * 16384 * 64 + lane['cq_tail'] * 64
    cq_addresses = {cq_offset, lane['rank'] * 0x2000000000 + cq_offset}
    for event in events:
        if not isinstance(event, dict):
            continue
        label = clean_label(event.get('name'))
        if label:
            names[label] += 1
        fields = event.get('args', {})
        if not isinstance(fields, dict):
            continue
        for key, value in fields.items():
            if clean_label(key):
                fields_seen[key] += 1
            if re.search(r'addr', key, re.IGNORECASE):
                address = address_word(value)
                if address in cq_addresses:
                    address_hits[label] += 1
            if re.search(r'(?i)(wq|qp|sq|cq).*?(n|id|num|idx)$', key) and str(value) == str(lane['wqn']):
                matches[label] += 1
    return {'bytes': size, 'events': len(events), 'arg_keys': fields_seen.most_common(20),
            'doc_keys': sorted(filter(None, map(clean_label, doc)))[:12] if isinstance(doc, dict) else [],
            'event_names': names.most_common(8), 'wqn_event_names': matches.most_common(8),
            'next_cqe_address_hits': address_hits.most_common(8)}


pending = [lane for lane in lanes if lane.get('sq_head', 0) > lane.get('sq_tail', 0)]
trace_summaries = [{'rank': lane['rank'], **trace_for(lane)} for lane in pending if lane['rank'] in ba_traces]

print(json.dumps({'incomplete_lanes': lanes, 'trace_counts': trace_counts,
                  'pending_trace_summaries': trace_summaries}, separators=(',', ':')))
