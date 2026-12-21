"""Persist all original four-capture files; report inventory, not SDK completeness."""
from connection import *
from control_fanout import fanout
import base64,hashlib,tarfile,io,sys
sdk=evidence/'sdk';analyzer='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216'
assert subprocess.check_output(['git','-C',str(sdk),'rev-parse','HEAD'],text=True).strip()==analyzer
sys.path.insert(0,str(sdk/'tools/profiling/python'))
from tilexr_profiling.manifest import mapping_fingerprint
fingerprint=mapping_fingerprint(evidence/'mainbc27.mapping.json')
assert fingerprint=='6df351b52935208dfcab00a899a8fe19847a21ed59054dd2005c392ede421476'
for case in args['cases']:
 label=case['label'];assert re.fullmatch('[A-Za-z0-9_.-]+',label)
 saved=json.loads((evidence/'cases'/(label+'-summary.json')).read_text());assert saved['status']=='PASS'
 bindings=[]
 for ordinal in range(4):
  expected=json.loads((evidence/'cases'/(label+'-expected')/(str(ordinal)+'.json')).read_text())
  bindings.append(dict(ordinal=ordinal,schedule_iteration=ordinal,role='i0' if ordinal==0 else 'formal',capture=expected['capture_id']))
 captures=[b['capture'] for b in bindings]
 remote=r'''
from pathlib import Path
import os,json,shutil,hashlib,tarfile,io,base64
index=int(os.environ['MA_CURRENT_INSTANCE_NAME'].rsplit('worker-',1)[-1]);assert 0<=index<8
source=Path(SOURCE)/'profile';assert source.is_dir()
target=Path(SHARED)/'nodes'/('worker-'+str(index))/'results'/LABEL/'profile'
inventory=[]
for capture in CAPTURES:
 folder=source/capture;assert folder.is_dir()
 for rank in range(8*index,8*index+8):
  record=folder/('rank-'+str(rank)+'.records.bin');assert record.is_file()
  assert list(folder.glob(record.name+'.manifest-*.json'))
  assert (folder/(record.name+'.completion.json')).is_file()
  inventory.append(dict(capture=capture,rank=rank,bytes=record.stat().st_size,sha256=hashlib.sha256(record.read_bytes()).hexdigest()))
for path in source.rglob('*'):
 if not path.is_file():continue
 out=target/path.relative_to(source);out.parent.mkdir(parents=True,exist_ok=True)
 if out.exists():assert hashlib.sha256(out.read_bytes()).digest()==hashlib.sha256(path.read_bytes()).digest()
 else:shutil.copy2(path,out)
buffer=io.BytesIO()
with tarfile.open(fileobj=buffer,mode='w:gz') as archive:archive.add(source,arcname='profile')
print('__TIGHT_INVENTORY__'+json.dumps(inventory))
print('__PROFILE_ARCHIVE__'+base64.b64encode(buffer.getvalue()).decode())
'''.replace('SOURCE',repr(base+'/results/'+label)).replace('SHARED',repr(shared)).replace('LABEL',repr(label)).replace('CAPTURES',repr(captures))
 nodes=fanout(shlex.join(['python3','-c',remote]),timeout=120,label=label+'-raw-capture')
 inventory=[]
 for node in nodes:
  text=base64.b64decode(node['stdout']).decode()
  inventory+=json.loads(text.split('__TIGHT_INVENTORY__',1)[1].splitlines()[0])
 assert len(inventory)==256 and {(r['rank'],r['capture']) for r in inventory}=={(r,c) for r in range(64) for c in captures}
 result=dict(label=label,library_revision='bc27e50b6f83de0835d829d90563520881e6eb6c',analyzer_revision=analyzer,skew_revision='683decec47eddb8f1632155e78695743b6c7fa46',mapping_fingerprint=fingerprint,capture_binding=bindings,record_files=len(inventory),shared=shared+'/nodes/worker-*/results/'+label+'/profile',scope='All original records and sidecars retained. File inventory only; SDK completeness and physical-route coverage still require separate analysis. No ON performance conclusion.')
 payload=json.dumps(dict(result=result,inventory=inventory),indent=2)
 (evidence/(label+'-capture-binding.json')).write_text(payload)
 p=cloud(0,'cat > '+shared+'/summary/'+label+'-capture-binding.json',payload.encode());assert p.returncode==0
 print(json.dumps(result),flush=True)
