# Copyright (c) 2026 TileXR Project.
"""Relate incomplete intra-server lanes to their queue state in the saved snapshot."""

from collections import Counter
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
for path in case.rglob('*'):
    if path.is_file():
        for pattern in patterns:
            if pattern in path.name:
                trace_counts[pattern] += 1

print(json.dumps({'incomplete_lanes': lanes, 'trace_counts': trace_counts}, separators=(',', ':')))
