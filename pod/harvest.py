"""After release, validate all ranks and export local traces on node 0."""
import hashlib
import json
from pathlib import Path
import sys

root = Path(cfg['root'])
sys.path.insert(0, str(root/'src/tests/dispatch_comm'))
from export_trace import export

folder = root/cfg['run']/'results'
selected = export(folder)
traces = sorted((folder/'perfetto').glob('epoch-*.json'))
assert len(traces) == 25
digests = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in traces}
(folder/'trace-sha256.json').write_text(json.dumps(digests,indent=2))
name = f"epoch-{selected['epoch']:02}.json"
records = selected['ranks']
base = min(r['entry'] for r in records)
# Only numeric, relative timings for the median epoch. No raw profile or device identifiers.
times = [[r['rank'],r['error'],r['entry']-base,r['first']-base,r['last']-base,
          *[v-base for v in r['arrival']],*[v-base for v in r['ready']]] for r in records]
print(json.dumps(dict(summary=json.loads((folder/'summary.json').read_text()),
                      trace=str(folder/'perfetto'/name),sha256=digests[name],
                      epoch=selected['epoch'],skew_ns=selected['release_skew_cycles'],
                      relative_ns=times),separators=(',',':')))
