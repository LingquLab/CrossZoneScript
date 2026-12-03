"""Bounded, read-only native CANN and prior TileXR evidence inventory."""
import json
import pathlib
import runpy
import subprocess

REMOTE = r'''
import concurrent.futures, json, pathlib, re, subprocess
C=pathlib.Path('/usr/local/Ascend/cann-9.3.0')
B=pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1/source')
def run(args, timeout=15):
 try:
  p=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
  return p.stdout
 except subprocess.TimeoutExpired:
  return ''
def cast():
 files=run(['rg','--files',str(C/'include'),str(C/'tools/tikcpp')]).splitlines()
 candidates=[f for f in files if re.search(r'(micro.*cast|cast.*impl|cast.*interface|cast.*struct)',f,re.I) and f.endswith(('.h','.hpp'))][:35]
 rows=[]
 for f in candidates:
  lines=pathlib.Path(f).read_text(errors='replace').splitlines()
  for i,l in enumerate(lines):
   if re.search(r'fp8_e4m3fn|SatMode::SAT|satMode|sat_mode|saturat',l,re.I):
    lo=max(0,i-1);hi=min(len(lines),i+3)
    rows.append({'file':f,'line':i+1,'context':lines[lo:hi]})
    if len(rows)>=12:break
  if len(rows)>=12:break
 return {'searched_headers':len(candidates),'matches':rows}
def peer():
 roots=[pathlib.Path('/root/tilexr-link-6473-v1'),pathlib.Path('/root/tilexr-build-validation')]
 inventory=[]
 for root in roots:
  if root.exists():inventory.append({'root':str(root),'children':[p.name for p in root.iterdir()][:30]})
 files=[]
 for root in roots:
  if root.exists():files+=run(['rg','--files','--hidden','-g','!**/third-party/**','-g','!**/.git/**','-g','!**/source/**','-g','!**/cann-view/**',str(root)],20).splitlines()
 bins=[f for f in files if re.search(r'(unitest|peer|mte|test.*thread|thread.*test)',pathlib.Path(f).name,re.I)][:18]
 records=[f for f in files if f.endswith(('.json','.log','.txt','.sh')) and not re.search(r'quant-mte-|CMake|cmake|Makefile',f)][:100]
 hits=[]
 for f in records:
  p=pathlib.Path(f)
  if p.stat().st_size>2000000:continue
  ls=p.read_text(errors='replace').splitlines()
  for i,l in enumerate(ls):
   if re.search(r'InitThread|InitAll|unitest|peer.*(PASS|success)|MTE.*(PASS|success)',l,re.I):
    hits.append({'file':f,'line':i+1,'text':l[:400]})
    if len(hits)>=12:break
  if len(hits)>=12:break
 source_hits=[]
 for rel in ['src/comm/tilexr_comm.cpp','tests/unitest.cpp','tests/unitest/README.md']:
  p=B/rel
  if not p.exists():continue
  ls=p.read_text(errors='replace').splitlines()
  if rel.endswith('tilexr_comm.cpp'):
   for a,b in [(1008,1066),(1094,1140)]:
    for i in range(a-1,min(b,len(ls))):
     if re.search(r'peerMem|memPtr|InitMem|InitCommon|EnablePeer|devId|deviceId|peer|mems',ls[i],re.I):source_hits.append({'file':rel,'line':i+1,'text':ls[i][:220]})
 testfiles=run(['rg','--files',str(B/'tests'),str(B/'src')]).splitlines()
 qtests=[f for f in testfiles if re.search(r'(quant|mxfp8|fp8|unitest|mte)',pathlib.Path(f).name,re.I)]
 edge=[]
 for f in qtests[:45]:
  if not f.endswith(('.cpp','.h','.py','.md','.sh')):continue
  ls=pathlib.Path(f).read_text(errors='replace').splitlines()
  for i,l in enumerate(ls):
   if re.search(r'448|508|0x7[eEfF]|saturat|overflow|float8_e4m3|InitThread|TileXRCommInitAll',l,re.I):
    edge.append({'file':f,'line':i+1,'text':l[:240]})
    if len(edge)>=14:break
  if len(edge)>=14:break
 return {'inventory':inventory,'executable_or_test_candidates':bins,'prior_record_hits':hits,'source_peer_lines':source_hits[:16],'quant_boundary_test_hits':edge,'search_bounded':True,'no_execution_of_binaries':True}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as e:
 a=e.submit(cast);b=e.submit(peer)
 result={'read_only':True,'npu_launch':False,'cann_version':'9.3.0','cast':a.result(),'peer':b.result()}
out=pathlib.Path('/root/tilexr-build-validation/quant-mte-7c8017b76ffe-local-v1/fp8-peer-readonly.json')
out.write_text(json.dumps(result,indent=2))
# Keep the unabridged scoped report green; bounded snippets only return here.
print(json.dumps(result))
'''
def main():
 helper=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(helper['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=110)
 pathlib.Path('quant-fp8-peer-readonly.transport.log').write_text(p.stdout+p.stderr)
 assert p.returncode==0,p.stderr[-400:]
 obj=json.loads(p.stdout)
 # Full report stays local; avoid transport oversize without losing native paths.
 pathlib.Path('quant-fp8-peer-readonly.json').write_text(json.dumps(obj,indent=2))
 while len(json.dumps(obj))>12500:
  a=obj['cast']['matches'];b=obj['peer']['source_peer_lines'];c=obj['peer']['quant_boundary_test_hits']
  if len(a)>6:a.pop()
  elif len(b)>8:b.pop()
  elif len(c)>8:c.pop()
  else:break
 print(json.dumps(obj))
if __name__=='__main__':main()
