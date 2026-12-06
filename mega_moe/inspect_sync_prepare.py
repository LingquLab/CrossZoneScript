"""Inspect only this session's failed preparation and live processes."""
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8' / 'urma-bench/ssh-deps'))
local = Path.cwd() / 'urma-bench/combine-ab/prepare-initial'
report = {'local_segment_exists': local.is_dir(),
          'local_files': sorted(p.name for p in local.iterdir()) if local.is_dir() else []}
source = r'''
import json, pathlib, subprocess
paths = ['/tmp/mega-moe-e1cbe846-sync-ab', '/tmp/mega-moe-e1cbe846-combine-ab', '/tmp/mega-moe-e1cbe846-combine-ab/prepare-initial']
r = {'host_paths': {p: pathlib.Path(p).exists() for p in paths}}
code = """import json,pathlib,subprocess
root=pathlib.Path('/deepep-test/megamoe-ep64-results/codex-e1cbe846-combine-ab')
r={'results_exist': root.exists(), 'source_root_exists': pathlib.Path('/workspace/codex-e1cbe846-combine-ab').exists()}
p=root/'segment-prepare-initial/result.json'
if p.is_file():
 data=json.loads(p.read_text())
 r['saved_result']={k:data.get(k) for k in ('status','action','error_type','reason','npu_work_started')}
proc=subprocess.run(['ps','-eo','pid,args'],capture_output=True,text=True,timeout=10)
assert proc.returncode==0
r['task_process_count']=sum('e1cbe846' in line and 'python3 -c' not in line and 'docker exec' not in line for line in proc.stdout.splitlines())
print(json.dumps(r))"""
p = subprocess.run(['docker','exec','deepep_test','/usr/bin/python3','-c',code],capture_output=True,text=True,timeout=25)
assert p.returncode == 0 and not p.stderr
r['container'] = json.loads(p.stdout)
print(json.dumps(r))
'''
with connect(0) as client:
    stdin, out, err = client.exec_command(shlex.join(['python3', '-c', source]), timeout=40)
    stdin.close()
    raw, errors = out.read(12000), err.read(1024)
    assert out.channel.recv_exit_status() == 0 and not errors
    report['remote'] = json.loads(raw)
print(json.dumps(report))
