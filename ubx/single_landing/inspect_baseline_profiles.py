"""Check retained baseline trace metadata and event names; return a small path summary."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy


with contextlib.redirect_stdout(io.StringIO()):
    inventory = runpy.run_path(str(Path(__file__).with_name('locate_baseline_traces.py')))
assert not inventory['limited']
rows = []
for bundle in inventory['rows']:
    if 'single' in bundle['path'].lower():
        continue
    sample = None
    for directory, dirs, files in os.walk(bundle['path'], followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(directory) / d).is_symlink())
        for name in sorted(files, key=lambda name: ('last' not in name.lower(), name)):
            if (name.endswith('.json') and 'trace' in name.lower()
                    and 'manifest' not in name.lower() and 'average' not in name.lower()):
                path = Path(directory) / name
                if path.is_symlink() or path.stat().st_size > 32 * 1024 * 1024:
                    continue
                try:
                    doc = json.loads(path.read_bytes())
                except (ValueError, UnicodeError):
                    continue
                if isinstance(doc, dict) and isinstance(doc.get('traceEvents'), list):
                    sample = path
                    break
        if sample:
            break
    if not sample:
        continue
    meta = doc.get('metadata', {})
    names = {event.get('name') for event in doc['traceEvents'] if event.get('ph') == 'X'}
    evidence = sorted(names & {'planning', 'route_sync', 'route_peer_flag_wait',
        'receiver_info_sync', 'plan_route_encode', 'plan_directory_build',
        'watch_window', 'send_issue', 'submit_window'})
    rows.append({'path': bundle['path'], 'revision': meta.get('revision', bundle['revision']),
                 'profile_mode': meta.get('profile_mode'), 'sample_round': meta.get('round'),
                 'has_internal_events': bool(evidence), 'event_examples': evidence[:5],
                 'sample': str(sample.relative_to(bundle['path'])),
                 'trace_named_files': bundle['trace_files']})

Path('baseline-profile-inventory.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
preferred = [row for row in rows if str(row['revision']).startswith(('e0dad77', 'a860371'))]
older = [row for row in rows if row not in preferred and row['has_internal_events']]
older.sort(key=lambda row: (not str(row['revision']).startswith('b776d5d'), row['path']))
result = {'checked_bundles': len(rows), 'closest_baseline': preferred,
          'older_full_examples': older[:2]}
encoded = json.dumps(result, separators=(',', ':'))
assert len(encoded.encode('utf-8')) < 4096
print(encoded)
