"""Verify all ranks, actual runtime provenance and deliver four matched traces."""
import base64
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

node64 = base64.b64encode((Path(__file__).parent / 'harvest_node.py').read_bytes()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
controller=json.loads(Path('/dev/shm/ep-tilexr-foundation-controller-4abdd6b8-v1/result.json').read_text())
assert controller['status']=='PASS' and controller['phase']=='FINISHED'
assert len(controller['cleanup'])==2 and all(c['owned_remaining']==0 for c in controller['cleanup'])
node64=NODE64
def read(i):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 cmd='docker exec deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)+' '+str(i)
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),cmd],capture_output=True,text=True,timeout=35)
 assert r.returncode==0,'Completed artifact reader failed on node '+str(i)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(read,[0,1]))
print(json.dumps(dict(nodes=nodes,performance_contended=controller['performance_contended'])))
'''.replace('NODE64', repr(node64))
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=70))
nodes = record['nodes']
manifests, summaries, rounds = {}, {}, {}
expected_cases = [('hccl_exact', 8), ('hccl_exact', 12), ('tilexr_domain', 8), ('tilexr_domain', 12)]
for node in nodes:
    for rank in range(node['node'] * 8, node['node'] * 8 + 8):
        prefix, files = 'rank%02d/' % rank, node['files']
        manifests[rank] = json.loads(files[prefix + 'manifest.json'])
        summaries[rank] = json.loads(files[prefix + 'summary.json'])
        rounds[rank] = [json.loads(line) for line in files[prefix + 'rounds.jsonl'].splitlines()]
        assert json.loads(files[prefix + 'progress.json'])['stage'] == 'closed'
        layouts = json.loads(files[prefix + 'layouts.json'])
        assert [x['mode'] for x in layouts] == ['hccl_exact', 'tilexr_domain']
        assert layouts[1]['domain_owner'] == 'TileXR' and layouts[1]['stride'] == 0
        assert layouts[1]['tilexr_library_sha256'] == '885a0b341ad7cdd12c5d8e24c1627afa79be3e563abbad2bbe084cafae5b8408'
        assert layouts[1]['verification_bytes'] == 1310720 + 4096
assert set(manifests) == set(range(16))
hashes = {m['clock_module_sha256'] for m in manifests.values()}
assert hashes == {'0de6f9e3671b30855bd5e4a2f8280811f363d27ff7ea6aa6b8eb7ee73ed05ba2'}
for rank in range(16):
    m = manifests[rank]
    assert m['rank'] == rank and m['actual_world'] == 16 and m['native_peer_count'] == 16
    assert m['deployment']['revision'] == '2affd6e8aa9e442d96bbd6bc5e13960eadfea4be'
    assert m['clock_package'] == '0.3.0' and m['modes'] == ['hccl_exact', 'tilexr_domain']
    assert [(s['mode'], s['peer']) for s in summaries[rank]] == expected_cases
    assert summaries[rank] == summaries[0]
    assert all(s['status'] == 'PASS' and s['samples'] == 5 and s['bytes_per_sender'] == 61440
               for s in summaries[rank])
    assert len(rounds[rank]) == 32 and all(r['valid'] for r in rounds[rank])
for index in range(32):
    rows = [rounds[r][index] for r in range(16)]
    assert len({(r['mode'], r['peer'], r['iteration'], r['profile']) for r in rows}) == 1
    assert len({r['clock']['reference_cycle'] for r in rows}) == 1
    assert len({r['clock']['cycles_per_us'] for r in rows}) == 1
profiles, traces = {}, {}
for mode, peer in expected_cases:
    stem = '%s-peer%02d' % (mode, peer)
    profiles[(mode, peer)] = json.loads(nodes[0]['files']['rank00/' + stem + '-profile.json'])
    content = nodes[0]['files']['rank00/' + stem + '.perfetto.json']
    slices = [e for e in json.loads(content)['traceEvents'] if e['ph'] == 'X']
    assert len(slices) == 50 and all(e['dur'] >= 0 for e in slices)
    assert sum(e['name'] == 'INIT' for e in slices) == 1
    assert sum(e['name'] == 'MTE3_DRAIN' for e in slices) == 1
    traces[stem] = content
# Copy only after all expected ranks, payloads, references and traces pass.
destination = Path('D:/project/moegaMoePod/benchMark测试/ep-tilexr-foundation-20261216')
destination.mkdir(parents=True, exist_ok=True)
for node in nodes:
    for relative, content in node['files'].items():
        path = destination / ('node%d' % node['node']) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8', newline='\n')
deliveries = []
for stem, content in traces.items():
    path = destination / (stem + '.perfetto.json')
    path.write_text(content, encoding='utf-8', newline='\n')
    deliveries.append(dict(path=str(path), bytes=path.stat().st_size,
                           sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
verified = dict(status='PASS', read_only=True, npu_started=False, ranks_verified=16,
                rounds_per_rank=32, common_reference_verified=True,
                actual_tilexr_domain_verified=True, performance_contended=record['performance_contended'],
                cases=[dict(s, profile_global_us=profiles[(s['mode'],s['peer'])]['global_us'],
                            profile_mte3_drain_us=profiles[(s['mode'],s['peer'])]['mte3_drain_us'])
                       for s in summaries[0]], perfetto=deliveries)
(destination / 'verification.json').write_text(json.dumps(verified,indent=2),encoding='utf-8')
print(json.dumps(verified))
