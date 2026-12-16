"""Verify all 32 ranks and deliver EP32 Perfetto files locally on Windows."""
import base64
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

node64 = base64.b64encode((Path(__file__).parent / 'harvest_node.py').read_bytes()).decode()
remote = '''import base64,concurrent.futures,json,shlex,subprocess
node64 = NODE64
def read_node(i):
    code = "import base64;exec(base64.b64decode(" + repr(node64) + "))"
    command = 'docker exec deepep_test /usr/local/python3.12.13/bin/python3 -c ' + shlex.quote(code) + ' ' + str(i)
    r = subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5',
                        'root@7.248.102.' + str(57+i),command],capture_output=True,text=True,timeout=45)
    assert r.returncode == 0, 'Artifact read failed on node ' + str(i)
    return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    rows = list(pool.map(read_node, range(4)))
print(json.dumps(rows))
'''.replace('NODE64', repr(node64))
nodes = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=90))
manifests, summaries, rounds, profiles, traces = {}, {}, {}, {}, {}
for node in nodes:
    for rank in range(node['node'] * 8, node['node'] * 8 + 8):
        prefix = 'rank%02d/' % rank
        files = node['files']
        manifests[rank] = json.loads(files[prefix + 'manifest.json'])
        summaries[rank] = json.loads(files[prefix + 'summary.json'])
        rounds[rank] = [json.loads(line) for line in files[prefix + 'rounds.jsonl'].splitlines()]
        assert json.loads(files[prefix + 'progress.json'])['stage'] == 'closed'
assert set(manifests) == set(range(32))
hashes = {m['clock_module_sha256'] for m in manifests.values()}
assert len(hashes) == 1
targets = [8, 12, 16, 20, 24, 28]
for rank in range(32):
    m = manifests[rank]
    assert m['rank'] == rank and m['actual_world'] == 32 and m['native_peer_count'] == 32
    assert m['clock_package'] == '0.3.0'
    assert len(summaries[rank]) == 6 and summaries[rank] == summaries[0]
    assert all(s['status'] == 'PASS' and s['samples'] == 5 and s['bytes_per_sender'] == 61440
               for s in summaries[rank])
    assert [s['peer'] for s in summaries[rank]] == targets
    assert len(rounds[rank]) == 48 and all(r['valid'] for r in rounds[rank])
for index in range(48):
    rows = [rounds[r][index] for r in range(32)]
    assert len({(r['peer'], r['iteration'], r['profile']) for r in rows}) == 1
    assert len({r['clock']['reference_cycle'] for r in rows}) == 1
    assert len({r['clock']['cycles_per_us'] for r in rows}) == 1
for peer in targets:
    files = nodes[0]['files']
    profiles[peer] = json.loads(files['rank00/peer%02d-profile.json' % peer])
    traces[peer] = files['rank00/peer%02d.perfetto.json' % peer]
    events = json.loads(traces[peer])['traceEvents']
    slices = [e for e in events if e['ph'] == 'X']
    assert len(slices) == 50 and all(e['dur'] >= 0 for e in slices)
    assert sum(e['name'] == 'INIT' for e in slices) == 1
    assert sum(e['name'] == 'MTE3_DRAIN' for e in slices) == 1
destination = Path('D:/project/moegaMoePod/benchMark测试/ep32-memprobe-20261216')
destination.mkdir(parents=True, exist_ok=True)
for node in nodes:
    for relative, content in node['files'].items():
        path = destination / ('node%d' % node['node']) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8', newline='\n')
deliveries = []
for peer, content in traces.items():
    path = destination / ('peer%02d-ep32.perfetto.json' % peer)
    path.write_text(content, encoding='utf-8', newline='\n')
    deliveries.append(dict(peer=peer, path=str(path), bytes=path.stat().st_size,
                           sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
record = dict(status='PASS', read_only=True, npu_started=False, ranks_verified=32,
              rounds_per_rank=48, common_reference_verified=True,
              clock_package='0.3.0', clock_module_sha256=next(iter(hashes)),
              cases=[dict(s, profile_global_us=profiles[s['peer']]['global_us'],
                          profile_mte3_drain_us=profiles[s['peer']]['mte3_drain_us'])
                     for s in summaries[0]], perfetto=deliveries)
(destination / 'verification.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
print(json.dumps(record))
