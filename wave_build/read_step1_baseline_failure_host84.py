"""Read Step1 baseline build failure; no rebuild or device launch."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,shlex
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v1/baseline-build')
p=json.loads((root/'prepare-receipt.json').read_text());log=root/'native-wheel.log';lines=log.read_text(errors='replace').splitlines()
indices=[i for i,s in enumerate(lines) if any(k in s for k in ['ld.lld: error:','fatal error:','undefined reference','CMake Error',': error:','RuntimeError:','AssertionError:']) and 'subprocess-exited-with-error' not in s]
# Keep distinct errors, so repeated target failures do not hide the new cause.
errors=[];seen=set()
for i in indices:
 key=lines[i].strip()
 if key in seen:continue
 seen.add(key);errors.append(dict(line=i+1,text='\n'.join(s[:230] for s in lines[i:min(i+2,len(lines))])))
 if len(errors)==4:break
r=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.84',build={k:p.get(k) for k in ['status','phase','error_type','revision','cann']},errors=errors,log_bytes=log.stat().st_size)
r['child_links']=[]
for f in (root/'baseline-source').rglob('link.txt'):
 if not any(k in str(f) for k in ['deepep_clos_kernels.dir','deepep_kernels.dir']):continue
 tokens=shlex.split(f.read_text());r['child_links'].append(dict(target=f.parent.name,linker_flags=[s[:160] for s in tokens if s.startswith('-L')]))
 if len(r['child_links'])==2:break
r['shared_flags']=[]
for f in list((root/'baseline-source').rglob('CMakeCache.txt'))[:6]:
 flags=[s[:200] for s in f.read_text(errors='replace').splitlines() if s.startswith('CMAKE_SHARED_LINKER_FLAGS:')]
 if flags:r['shared_flags'].extend(flags)
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=3500;print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.84'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('host84-step1-baseline-failure.stdout.log').write_text(q.stdout);Path('host84-step1-baseline-failure.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only baseline diagnosis failed'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
