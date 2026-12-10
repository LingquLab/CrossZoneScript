"""Classify retained wrong-field samples using the pinned route fixture; do not launch kernels."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import collections,hashlib,json,pathlib,struct,sys
root=pathlib.Path(sys.argv[1]);case=root/sys.argv[2]
data=(root/'fixtures/ep16/bs512/expert_ids.bin').read_bytes()
assert hashlib.sha256(data).hexdigest()=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
routes=struct.unpack('<'+str(len(data)//4)+'I',data)
def nda_selected(source,token):
 count=0
 for t in range(token//128*128,token+1):
  peers=[routes[(source*512+t)*8+k]//24 for k in range(8)]
  before=count;count+=any(source//4!=p//4 and ((source^p)&2) for p in peers)
 return count*65//200>before*65//200
paths=collections.Counter();offsets=collections.Counter();examples=[];total=0
for file in sorted(case.glob('rank*/failure-round0.json')):
 row=json.loads(file.read_bytes());dest=row['rank'];fields=row.get('output_fields',{});total+=fields.get('hidden_bad_rows',0)
 for item in fields.get('first',[]):
  expert,source,token=item['expected_identity'];assert expert//24==dest
  if source==dest:path='source_local_mem'
  elif source//4==dest//4 or not((source^dest)&2):path='source_urma_direct'
  elif nda_selected(source,token):path='nda'
  else:path='relay_mem_fullmesh_second' if not(token&1) else 'relay_mem_clos_second'
  paths[path]+=1;offsets[str(item['first_byte'][0])]+=1
  if len(examples)<8:examples.append([dest,source,token,path,*item['first_byte']])
print(json.dumps({'hidden_bad_rows':total,'retained_samples':sum(paths.values()),'paths':dict(paths),'offsets':dict(offsets),'examples':examples},separators=(',',':')))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);a=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 revision=a['revision'];assert re.fullmatch('[a-f0-9]{40}',revision);attempt=int(a.get('attempt',1))
 host=a['host'];assert host=='root@90.90.93.184'
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 command=['python3','-','/root/ubx-ep16-urma-'+revision[:12],f'bs512-full-nda32p5-urma-{attempt}']
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(command)],input=REMOTE.encode(),capture_output=True,timeout=45)
 Path('ep16-sgl-failure-paths.green.log').write_bytes(r.stdout+r.stderr);assert r.returncode==0,'read retained path samples failed'
 text=json.dumps(json.loads(r.stdout),separators=(',',':'));assert len(text.encode())<2500;print(text)
if __name__=='__main__':main()
