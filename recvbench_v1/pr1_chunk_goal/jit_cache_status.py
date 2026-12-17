"""Read actual task JIT readiness and exact recovery-controller liveness."""
import contextlib,hashlib,io,json,shlex
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from control_common import Control,ROOT,HOSTS,RUNC
from status import main as process_status

GUEST=r'''
import hashlib,json
from pathlib import Path
r=Path(ROOT_PATH);cache=r/'jit/candidate/cache';objects=[]
for p in sorted(cache.glob('mega_moe_dispatch_urma.*')):
 assert len(objects)<12
 source=p/'kernel.asc';binary=p/'kernel.o'
 raw=source.read_bytes() if source.is_file() else b''
 data=binary.read_bytes() if binary.is_file() else b''
 objects.append(dict(directory=p.name,source_sha256=hashlib.sha256(raw).hexdigest() if raw else None,
     binary_bytes=len(data),binary_sha256=hashlib.sha256(data).hexdigest() if data else None,
     binary_elf=data.startswith(b'\x7fELF'),files=sorted(x.name for x in p.iterdir() if x.is_file())))
compilers=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:a=[x.decode(errors='replace') for x in (p/'cmdline').read_bytes().split(bytes([0])) if x]
 except OSError:continue
 if a and Path(a[0]).name in ('bisheng','ld.lld') and any(str(r/'jit') in x for x in a):compilers.append(int(p.name))
print(json.dumps(dict(objects=objects,task_compilers=compilers)))
'''.replace('ROOT_PATH',repr(ROOT))

def main():
 stream=io.StringIO()
 with contextlib.redirect_stdout(stream):process_status()
 process=json.loads(stream.getvalue());assert process['execution'] is not None
 control=Control()
 with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(lambda host:control.call(host,RUNC+shlex.quote(GUEST),label='jit-readiness-audit',timeout=60),HOSTS))
 expected={'131ec158b4f9b97cb0b811d4dd55e5e37547a9dbfe41faf5c05b0be6d7616097','6408300bad36863c70326c324cef2330fee42f558994d044747a19fd5ff35282'}
 for row in rows:
  result=row.get('result') or {}
  row['required_cached_entries_ready']=row['ssh_exit']==0 and expected<={x['source_sha256'] for x in result.get('objects',[]) if x['binary_elf'] and x['binary_bytes']>1024}
 report=dict(scope='Read exact recovery PID and saved task JIT files only; no NPU queries, compile, mutation or replay',process=process,
     all_required_jit_entries_ready=all(row['required_cached_entries_ready'] for row in rows),hosts=rows)
 recovery=control.directory/'attempt-001-kill-recovery.json'
 report['kill_recovery']=json.loads(recovery.read_text()) if recovery.is_file() else None
 (control.directory/'jit-readiness-audit.json').write_text(json.dumps(report,indent=2))
 for row in report['hosts']:
  for obj in (row.get('result') or {}).get('objects',[]):obj.pop('files',None)
 if report['kill_recovery']:
  for row in report['kill_recovery']['hosts']:
   row.pop('node_launch',None)
   for log in row['logs'].values():log['first']=[x[:200] for x in log['first'][:1]]
 print(json.dumps(report))

if __name__=='__main__':main()
