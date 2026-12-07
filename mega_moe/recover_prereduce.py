#!/usr/bin/env python3
"""Read saved preparation and failure evidence, then report compact NPU occupancy."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect
from pod_ep64_status import probe


REMOTE = r'''
import json,pathlib,re,subprocess
results=pathlib.Path('/deepep-test/megamoe-ep64-results')
prepared=results/'codex-e1cbe846-prereduce-ab/prepared.json'
report={'prepared':prepared.is_file(),'builds':[]}
if prepared.is_file():
 data=json.loads(prepared.read_text())
 for row in data['builds']:
  source=pathlib.Path('/workspace/codex-e1cbe846-prereduce-ab')/row['variant']
  actual=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
  report['builds'].append({'variant':row['variant'],'revision':row['revision'],
   'status':row['status'],'checkout_matches':actual==row['revision'],
   'snapshot_exists':pathlib.Path(row['snapshot']).is_dir()})
failure=results/'codex-e1cbe846-matched-cleanup-ab/segment-run-matched-cleanup-all-bs-1/result.json'
if failure.is_file():
 data=json.loads(failure.read_text())
 report['previous_failure']={k:data.get(k) for k in ('status','error_type','reason')}
 active=data.get('active_case',{})
 folder=pathlib.Path(active['folder']) if active else None
 if folder and folder.parent==results/'codex-e1cbe846-matched-cleanup-ab':
  errors=[]
  for p in [folder/'controller.log',*sorted(folder.glob('megamoe_ep64_timer*/node[0-9][0-9].log'))]:
   if not p.is_file():continue
   for line in p.read_text(errors='replace').splitlines():
    if re.search(r'^(?:\w*(?:Error|Exception):|RESOURCE_BUSY_TIMEOUT:)',line) and not re.search(r'password|passwd|secret|token=|authorization',line,re.I):
     record={'file':p.name,'error':line[:300]}
     if record not in errors:errors.append(record)
     break
  report['previous_failure']['first_errors']=errors[:3]
print(json.dumps(report))
'''


def main():
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / 'urma-bench'
    root.mkdir(exist_ok=True)
    sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8/urma-bench/ssh-deps'))
    # Full connection diagnostics stay green-local, keeping the returned result short.
    with (root / 'prereduce-recovery-auth.log').open('a') as diagnostics, redirect_stdout(diagnostics):
        with connect(0) as client:
            stdin, out, err = client.exec_command(shlex.join([
                'timeout', '-k', '3', '40', 'docker', 'exec', 'deepep_test',
                '/usr/bin/python3', '-c', REMOTE]), timeout=50)
            stdin.close()
            raw, errors = out.read(8001), err.read(4097)
            assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 8000
            report = json.loads(raw)
        with ThreadPoolExecutor(max_workers=8) as pool:
            pods = list(pool.map(probe, range(8)))
    counts = Counter(card for pod in pods for card in pod['cards'])
    report['occupancy'] = {k: counts[k] for k in ('idle', 'busy', 'unknown')}
    report['read_only'] = True
    report['npu_work_started'] = False
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'FAIL', 'error_type': type(error).__name__,
                          'read_only': True, 'npu_work_started': False}))
        raise SystemExit(2)
