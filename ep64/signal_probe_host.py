"""Build a task-private signal tracer and inspect one CPU-only child tree on ep64-57."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess


HOST_DIRECTORY = '/tmp/pr3-recv-v5-host-signal01-20261216'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
    source = Path(__file__).with_name('signal_trace.c').read_bytes()
    native = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/OpenSSH/ssh.exe'
    ssh = str(native) if native.is_file() else shutil.which('ssh')
    assert ssh
    remote = r'''
import hashlib,json,subprocess,sys
from pathlib import Path
r=Path(HOST_DIRECTORY)
assert not r.exists(),'Host diagnostic already exists; inspect saved effects instead of replay'
r.mkdir(mode=0o700)
source=sys.stdin.buffer.read()
assert hashlib.sha256(source).hexdigest()==SOURCE_SHA
(r/'signal_trace.c').write_bytes(source)
(r/'state.json').write_text(json.dumps({'phase':'host-tracer-compile','source_sha256':SOURCE_SHA,'npu_workload_started':False}))
p=subprocess.run(['/usr/bin/gcc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',str(r/'signal_trace.c'),'-o',str(r/'signal_trace')],capture_output=True,timeout=35)
(r/'compile.stdout').write_bytes(p.stdout);(r/'compile.stderr').write_bytes(p.stderr)
assert p.returncode==0,'Task tracer compile failed; inspect saved stderr'
guest="import json,time,torch,torch_npu; assert not torch.npu.is_initialized(); print(json.dumps({'phase':'cpu-import-complete','npu_initialized':False}),flush=True); time.sleep(10)"
argv=[str(r/'signal_trace'),str(r/'signals.jsonl'),'/usr/bin/runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3','/opt/pr3/venv/bin/python3','-c',guest]
(r/'state.json').write_text(json.dumps({'phase':'host-tracer-running','source_sha256':SOURCE_SHA,'npu_workload_started':False}))
with (r/'probe.stdout').open('wb') as out,(r/'probe.stderr').open('wb') as err:
 p=subprocess.Popen(argv,stdout=out,stderr=err)
 timed_out=False
 try:code=p.wait(timeout=70)
 except subprocess.TimeoutExpired:
  timed_out=True;p.terminate()
  try:p.wait(timeout=10)
  except subprocess.TimeoutExpired:p.kill();p.wait(timeout=5)
  code=124
events=[]
log=r/'signals.jsonl'
if log.exists():
 for line in log.read_text().splitlines():events.append(json.loads(line))
imports=[]
for line in (r/'probe.stdout').read_text(errors='replace').splitlines():
 try:imports.append(json.loads(line))
 except ValueError:pass
result={'phase':'host-cpu-signal-observation','probe_exit':code,'timed_out':timed_out,'signals':events[:12],'cpu_import_records':imports,'npu_workload_started':False}
result['status']='OBSERVED' if code in (0,143,-15) and not timed_out else 'PROBE_FAILED'
if code not in (0,143,-15):result['stderr_tail']=(r/'probe.stderr').read_text(errors='replace').splitlines()[-4:]
(r/'result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result),flush=True)
'''.replace('HOST_DIRECTORY', repr(HOST_DIRECTORY)).replace('SOURCE_SHA', repr(hashlib.sha256(source).hexdigest()))
    saved = Path.cwd() / 'pr3-recv-v5-host-signal-source'
    saved.mkdir(exist_ok=True)
    process = subprocess.run([ssh, '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
        '-o', 'ServerAliveInterval=5', 'ep64-57', 'python3 -c ' + shlex.quote(remote)],
        input=source, capture_output=True, timeout=130)
    (saved / 'ssh.stdout').write_bytes(process.stdout)
    (saved / 'ssh.stderr').write_bytes(process.stderr)
    records = []
    for line in process.stdout.decode(errors='replace').splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:
            pass
    if process.returncode or not records:
        raise RuntimeError(json.dumps(dict(phase='host-cpu-signal-probe', ssh_exit=process.returncode,
            saved_host_directory=HOST_DIRECTORY,
            error_tail=[line[:500] for line in process.stderr.decode(errors='replace').splitlines()
                if line.strip() and not line.startswith('Authorized users only.')][-3:])))
    if records[-1].get('status') != 'OBSERVED':
        raise RuntimeError(json.dumps(records[-1])[-2400:])
    print(json.dumps(records[-1]), flush=True)


if __name__ == '__main__':
    main()
