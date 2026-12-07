"""Copy only verified final-round traces into a separate user-visible result folder."""
import hashlib
import json
from pathlib import Path
import shutil

revision = '9d830aaae91cd01362568bde982f418c77f686cc'
namespace = Path('ep32-localdirect-' + revision[:7]).resolve()
matrix = json.loads((namespace / 'direct-matrix-state.json').read_text(encoding='utf-8'))
assert matrix['revision'] == revision and matrix['status'] == 'EXITED' and matrix['stage'] == 'complete'
assert [case['bs'] for case in matrix['cases']] == [32, 64, 128, 256]
parent = Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')
assert parent.is_dir()
destination = parent / 'ep32-single-local-direct-9d830aa-round59'
assert not destination.exists(), 'Inspect the existing trace bundle before repeating'
manifest = {'revision': revision, 'warmup': 10, 'measured': 50, 'round': 59,
            'clock_aligned': True, 'profile_mode': 'full', 'local_sender_mode': 'direct_v1',
            'route_owner_layout': 'contiguous4_v1', 'traces': [], 'cases': matrix['cases']}
sources = []
for bs in (32, 64, 128, 256):
    summary = namespace / 'ep32-single-results' / revision / ('bs' + str(bs)) / 'verified-summary.json'
    result = json.loads(summary.read_text(encoding='utf-8'))
    assert result['passed'] and result['revision'] == revision
    assert result['trace_count'] == 32 and result['last_trace_round'] == 59
    assert sorted(trace['rank'] for trace in result['traces']) == list(range(32))
    for trace in result['traces']:
        source = Path(trace['file'])
        assert source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest() == trace['sha256']
        sources.append((bs, trace, source))
assert len(sources) == 128
destination.mkdir()
for bs, trace, source in sources:
    relative = Path('bs' + str(bs)) / ('rank' + str(trace['rank'])) / 'dispatch.last.trace.json'
    target = destination / relative
    target.parent.mkdir(parents=True)
    shutil.copy2(source, target)
    assert hashlib.sha256(target.read_bytes()).hexdigest() == trace['sha256']
    manifest['traces'].append({'bs': bs, 'rank': trace['rank'], 'file': relative.as_posix(),
                               'sha256': trace['sha256'], 'bytes': target.stat().st_size})
manifest_path = destination / 'ep32-local-direct-last-trace-manifest.json'
manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'destination': str(destination), 'trace_count': len(manifest['traces']),
                  'last_trace_round': 59, 'sha256_verified': True, 'manifest': str(manifest_path)}, separators=(',', ':')))
