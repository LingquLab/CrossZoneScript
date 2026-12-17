"""Compare saved code identity and submission distributions without running devices."""
import hashlib,json,os,shlex,shutil,struct,subprocess
from pathlib import Path

GUEST = r'''
import hashlib,json,struct
from pathlib import Path
def object_identity(p):
 raw=p.read_bytes();assert raw[:6]==b'\x7fELF\x02\x01'
 offset=struct.unpack_from('<Q',raw,40)[0]
 size,count,names=struct.unpack_from('<HHH',raw,58)
 sections=[struct.unpack_from('<IIQQQQIIQQ',raw,offset+i*size) for i in range(count)]
 name_section=sections[names];table=raw[name_section[4]:name_section[4]+name_section[5]]
 texts=[]
 for s in sections:
  name=table[s[0]:].split(b'\0',1)[0].decode()
  if name.startswith('.text'):
   data=raw[s[4]:s[4]+s[5]]
   texts.append(dict(name=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
 return dict(file=str(p),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),text_sections=texts)
report={}
for label,root in [('r8','/tmp/pr3-recvbench-20261217-ep64-r8'),('merged','/tmp/pr3-recvbench-20261217-pr1-r3')]:
 r=Path(root);objects=[]
 for folder in (r/'build/candidate',r/'build/dispatch-urma',r/'jit/candidate'):
  if folder.exists():
   for p in sorted(folder.rglob('kernel.o')):
    assert len(objects)<16
    identity=object_identity(p)
    source=p.parent/'kernel.asc'
    if source.is_file():
     text=source.read_text()
     identity['source_sha256']=hashlib.sha256(text.encode()).hexdigest()
     identity['defines']=[s for s in text.splitlines() if s.startswith('#define')][:40]
    objects.append(identity)
 report[label]=objects
print(json.dumps(report))
'''

def main():
 root=Path.cwd();state=root/'rbp-goal-control'
 ssh=Path(os.environ.get('WINDIR',r'C:\Windows'))/'System32/OpenSSH/ssh.exe'
 command=shlex.join(['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3','/opt/pr3/venv/bin/python3','-c',GUEST])
 p=subprocess.run([str(ssh) if ssh.is_file() else shutil.which('ssh'),'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','ep64-63',command],capture_output=True,timeout=90)
 (state/'code-diagnostic.stderr').write_bytes(p.stderr)
 assert p.returncode==0,('read-only-object-query',p.returncode)
 report=json.loads(p.stdout)
 (state/'code-diagnostic.json').write_text(json.dumps(report,indent=2))
 matches=[]
 for old in report['r8']:
  for new in report['merged']:
   old_text={s['name']:(s['bytes'],s['sha256']) for s in old['text_sections']}
   new_text={s['name']:(s['bytes'],s['sha256']) for s in new['text_sections']}
   if old_text==new_text:matches.append(dict(old=old['file'],new=new['file'],identical_device_text=True))
 desktop=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/ep64-balanced'
 distributions={}
 for label,name in [('r8','candidate-r8'),('merged','candidate-pr1-goal-a001')]:
  a=json.loads((desktop/name/'performance-analysis.json').read_text())
  d=a['kernel_details'];assert len(d)==1
  distributions[label]=dict(per_iteration=d[0]['per_iteration'],capture_identity={})
  for key in ('workspace_with_clock_bytes','sdk_payload_bytes','padding_dtype','task_queue_enable'):
   c=json.loads((desktop/name/'rank0000/capture.json').read_text())
   distributions[label]['capture_identity'][key]=c.get(key)
 (state/'submission-distributions.json').write_text(json.dumps(distributions,indent=2))
 compact={label:[{k:v for k,v in x.items() if k not in ('text_sections','defines')} for x in rows] for label,rows in report.items()}
 compact_distributions={label:dict(capture_identity=d['capture_identity'],iteration_means_us=[x['duration_us']['mean'] for x in d['per_iteration']],iteration_maxima_us=[x['duration_us']['max'] for x in d['per_iteration']]) for label,d in distributions.items()}
 print(json.dumps(dict(scope='Saved exact task ELF and profiler distributions only; no imports, build or NPU replay',objects=compact,matches=matches,distributions=compact_distributions)))

if __name__=='__main__':main()
