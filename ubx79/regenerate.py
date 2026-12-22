import json
import pathlib
import shlex
import subprocess
import sys

REMOTE = '/root/ubx79-74a12b6-KT2oHFa3'
SCRIPT = r'''
import pathlib,json,subprocess,os,time,shutil,collections
r=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')
old=pathlib.Path(json.loads((r/'test-latest.json').read_text())['output'])/'rootinfo.json'
directory=r/('fresh-rootinfo-'+time.strftime('%Y%m%dT%H%M%S')); directory.mkdir()
backup=directory/'obsolete'; backup.mkdir()
if old.is_file(): old.rename(backup/'previous-test-rootinfo.json')
print(json.dumps({'old_test_rootinfo_removed':not old.exists(),'backup':str(backup)}),flush=True)
helpfile=r/'hccn-tool-help.txt'
if helpfile.is_file(): print(json.dumps({'hccn_help':helpfile.read_text().splitlines()[:12]}),flush=True)
p=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
assert p.returncode==0
env=dict(v.split('=',1) for v in p.stdout.decode().split(chr(0)) if '=' in v)
env['LD_LIBRARY_PATH']=':'.join(['/root/selfgz182118911890/run_package/hcomm/x86_64-linux/lib64',env.get('LD_LIBRARY_PATH','')])
search=subprocess.run(['find','/root','/usr/local','-maxdepth','8','-name','root_info_generate','-o','-iname','*root*info*.py','-o','-iname','*rank*table*.py'],capture_output=True,text=True,timeout=45)
paths=[pathlib.Path(v) for v in search.stdout.splitlines() if pathlib.Path(v).is_file()]
tools=[v for v in paths if v.name=='root_info_generate' and os.access(v,os.X_OK)]
print(json.dumps({'generator_binaries':[str(v) for v in tools[:12]],'generator_python_candidates':[str(v) for v in paths if v.suffix=='.py'][:20]}),flush=True)
assert tools,'No installed root_info_generate binary found; old configuration was backed up, not reused'
tool=next((v for v in tools if '/1221tests/shmem749/' in str(v)),tools[0])
for library in [tool.parent.parent/'lib',tool.parent.parent/'lib64']:
 if library.is_dir(): env['LD_LIBRARY_PATH']=str(library)+':'+env['LD_LIBRARY_PATH']
link=subprocess.run(['ldd',str(tool)],env=env,capture_output=True,text=True,timeout=20)
assert link.returncode==0 and 'not found' not in link.stdout,'Generator library linkage missing: '+link.stdout[-1500:]
documents=[]
for device in range(16):
 p=subprocess.run([str(tool),str(device)],env=env,capture_output=True,text=True,timeout=25)
 (directory/('device'+str(device)+'.log')).write_text(p.stdout+p.stderr)
 assert p.returncode==0,'Generator failed on device '+str(device)+': '+(p.stdout+p.stderr)[-1400:]
 found=None; decoder=json.JSONDecoder()
 for offset,character in enumerate(p.stdout):
  if character!='{': continue
  try: candidate,_=decoder.raw_decode(p.stdout[offset:])
  except ValueError: continue
  if isinstance(candidate,dict) and isinstance(candidate.get('rank_list'),list): found=candidate; break
 assert found and len(found['rank_list'])==1,'No single-device RootInfo JSON from generator'
 assert int(found['rank_list'][0]['device_id'])==device,'Generator device binding mismatch'
 documents.append(found)
topologies={v['topo_file_path'] for v in documents}; assert len(topologies)==1
combined=dict(documents[0]); combined['rank_count']=16; combined['rank_list']=[v['rank_list'][0] for v in documents]
(directory/'raw-rootinfo.json').write_text(json.dumps(combined,indent=2))
normalization=[]
for rank in combined['rank_list']:
 entries=[]
 def walk(v):
  if isinstance(v,dict):
   if 'addr' in v: entries.append(v)
   for child in v.values(): walk(child)
  elif isinstance(v,list):
   for child in v: walk(child)
 walk(rank)
 seen=set(); disabled=[]
 # 端口只归属一个 EID：保留聚合地址，清空与其重叠的单端口映射；EID 地址和顺序不变。
 for index in sorted(range(len(entries)),key=lambda i:(-len(entries[i].get('ports',[])),i)):
  entry=entries[index]; ports=entry.get('ports')
  assert isinstance(ports,list) and all(isinstance(p,str) and p for p in ports)
  if any(port in seen for port in ports): entry['ports']=[]; disabled.append(index)
  else: seen.update(ports)
 assert any(len(v['ports'])==4 for v in entries),'Fresh RootInfo has no four-port EID'
 normalization.append({'device':rank['device_id'],'eids':len(entries),'disabled_duplicate_indices':disabled,'four_port_indices':[i for i,v in enumerate(entries) if len(v['ports'])==4]})
fresh=directory/'rootinfo.json'; fresh.write_text(json.dumps(combined,indent=2))
manifest={'directory':str(directory),'rootinfo':str(fresh),'raw_rootinfo':str(directory/'raw-rootinfo.json'),'generator':str(tool),'backup':str(backup),'normalization':normalization}
(r/'fresh-rootinfo-latest.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps({'fresh_rootinfo_generated':manifest}),flush=True)
# 使用此前同一查询程序核验新配置的实际硬件匹配，不运行带宽内核。
env['LD_LIBRARY_PATH']=str(r/'urma-install/lib')+':'+env['LD_LIBRARY_PATH']
verification=[]
for device in [0,4,8,12]:
 p=subprocess.run([str(r/'eid-probe'),str(device),str(fresh)],env=env,capture_output=True,text=True,timeout=40)
 (directory/('verify'+str(device)+'.log')).write_text(p.stdout+p.stderr)
 evidence=None
 for line in p.stdout.splitlines():
  try: value=json.loads(line)
  except ValueError: continue
  if isinstance(value,dict) and 'root_eid_matches' in value: evidence=value
 assert p.returncode==0 and evidence,'Fresh EID verification failed: '+p.stderr[-600:]
 active=[v for v in evidence['root_eid_matches'] if v['port_count']]
 assert all(v['hardware_index']>=0 for v in active),'Fresh RootInfo still contains an inactive hardware EID: '+json.dumps(evidence)
 assert any(v['port_count']==4 for v in active),'Four-port mapping absent'
 verification.append(evidence)
 print(json.dumps({'hardware_verification':evidence}),flush=True)
manifest['hardware_verified']=True; (r/'fresh-rootinfo-latest.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps({'fresh_configuration_ready':True,'rootinfo':str(fresh)}),flush=True)
'''


def main():
    stage = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
    (stage / 'regenerate-rootinfo.py').write_bytes(SCRIPT.encode())
    p = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', 'regenerate-rootinfo.py',
                        'root@90.90.93.79:' + REMOTE + '/'], cwd=stage,
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr[-1000:]
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                        'root@90.90.93.79', 'python3 -u ' + shlex.quote(REMOTE + '/regenerate-rootinfo.py')],
                       capture_output=True, text=True, timeout=720)
    (stage / 'regenerate-output.log').write_text(p.stdout + p.stderr, encoding='utf-8')
    print(p.stdout[-19000:])
    if p.returncode: sys.stderr.write(p.stderr[-2400:])
    raise SystemExit(p.returncode)


if __name__ == '__main__':
    main()
