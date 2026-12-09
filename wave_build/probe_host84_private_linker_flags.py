"""CPU-only replay of the failed device-library link with private output paths."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import hashlib,json,shlex,subprocess
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p2-build')
state=json.loads((build/'prepare-receipt.json').read_text());assert state['status']=='FAIL' and state['phase']=='native-wheel'
root=build.parent/'linker-smoke-v1';assert not root.exists();root.mkdir()
cann=Path('/usr/local/Ascend/cann-9.2.T101');library=cann/'lib64/libc_sec.so';assert library.is_file()
links=[p for p in (build/'wave-source').rglob('link.txt') if 'deepep_clos_kernels.dir' in p.parts]
assert len(links)==1,'Expected preserved failed CMake target'
link=links[0];cwd=link.parents[2];tokens=shlex.split(link.read_text());objects=[]
for value in tokens:
 if value.endswith('.o'):
  file=(cwd/value).resolve();assert file.is_relative_to(cwd.resolve()) and file.is_file();objects.append(str(file))
assert objects and len(objects)<100
prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
results=[];selected=None
for name,flags in [('control',[]),('search',['-L'+str(library.parent)]),('prefix',['-B'+str(library.parent)+'/'])]:
 args=[str(cann/'bin/bisheng'),'-shared','-fPIC',*flags,'-o',str(root/(name+'.so')),*objects,'-ldl']
 q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join(args)],capture_output=True,text=True,timeout=120,cwd=cwd)
 (root/(name+'.stdout.log')).write_text(q.stdout);(root/(name+'.stderr.log')).write_text(q.stderr)
 row=dict(name=name,flags=flags,exit_code=q.returncode,errors=[s[:240] for s in q.stderr.splitlines() if 'error:' in s][:2]);results.append(row)
 if name=='control':assert q.returncode!=0 and 'libc_sec.so' in q.stderr and 'Is a directory' in q.stderr,'Control did not reproduce the saved linker failure'
 if name!='control' and q.returncode==0:selected=flags;break
state=dict(status='PASS' if selected is not None else 'FAIL',host='90.90.93.84',device_launch=False,scope='CPU linker only; no NPU or library execution',object_count=len(objects),library=str(library.resolve()),library_sha256=hashlib.sha256(library.read_bytes()).hexdigest(),results=results,selected_flags=selected)
(root/'receipt.json').write_text(json.dumps(state,indent=2));print(json.dumps(state,separators=(',',':')))
raise SystemExit(0 if selected is not None else 1)
'''
q=subprocess.run([*find_ssh('90.90.93.84'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=420)
Path('private-linker.stdout.log').write_text(q.stdout);Path('private-linker.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail=d.get('results',d)
 except ValueError:detail='READ_SAVED_LINKER_PROBE'
 raise AssertionError('Private linker probe stopped: '+json.dumps(detail,separators=(',',':'))[:1600])
print(q.stdout.strip())
