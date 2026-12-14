"""Read current dataflag prestart evidence without replaying device work."""
import contextlib
import io
import json
from pathlib import Path
import sys

import payload
sys.path.append(str(Path(__file__).parent.parent / 'podc_m128_prestart'))
import diagnose as shared_diagnostics


if __name__ == '__main__':
    shared_diagnostics.build.ROOT = payload.ROOT
    shared_diagnostics.WORK = Path('D:/7_server_check/crose-zone/podc-dataflag-prestart-948612e9/bs256')
    shared_diagnostics.TASK = 'podc-dataflag685-prestarted-bs256-64p-20261214'
    original = shared_diagnostics.source
    def source():
        prefix, suffix = original().rsplit('print(json.dumps(out))', 1)
        compact = '''
offline=out.get('offline-state.json',{})
if 'nodes' in offline:offline['nodes']=[dict(host=r['host'],pass_=r['pass_'],npu_initialized=r.get('npu_initialized')) for r in offline['nodes']]
state=out.get('prestart-state.json',{})
if 'offline_verified_hosts' in state:state['offline_verified_hosts']=[dict(host=r['host'],pass_=r['pass_']) for r in state['offline_verified_hosts']]
for node in out.get('nodes',[]):
 container=node.get('evidence',{}).get('container',{})
 container['rank_errors']=container.get('rank_errors',[])[:1]
 container['worker_error_lines']=[line[-400:] for line in container.get('worker_error_lines',[])][-4:]
'''
        return prefix + compact + 'print(json.dumps(out))' + suffix
    shared_diagnostics.source = source
    with contextlib.redirect_stdout(io.StringIO()) as capture:
        code = shared_diagnostics.main()
    result = json.loads(capture.getvalue())
    result['stage'] = 'dataflag_prestart_saved_diagnostics'
    print(json.dumps(result))
    raise SystemExit(code)
