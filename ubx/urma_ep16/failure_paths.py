"""Classify retained wrong-field samples using the pinned route fixture; do not launch kernels."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import collections,hashlib,json,pathlib,struct,sys
root=pathlib.Path(sys.argv[1]);case=root/sys.argv[2];percent_x2=int(float(sys.argv[3])*2)
data=(root/'fixtures/ep16/bs512/expert_ids.bin').read_bytes()
assert hashlib.sha256(data).hexdigest()=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
routes=struct.unpack('<'+str(len(data)//4)+'I',data)
def nda_selected(source,token):
 count=0
 for t in range(token//128*128,token+1):
  peers=[routes[(source*512+t)*8+k]//24 for k in range(8)]
  before=count;count+=any(source//4!=p//4 and ((source^p)&2) for p in peers)
 return count*percent_x2//200>before*percent_x2//200
def classify(dest,source,token):
 if source==dest:return 'source_local_mem'
 if source//4==dest//4 or not((source^dest)&2):return 'source_urma_direct'
 if nda_selected(source,token):return 'nda'
 return 'relay_mem_fullmesh_second' if not(token&1) else 'relay_mem_clos_second'
paths=collections.Counter();offsets=collections.Counter();examples=[];total=0;rounds=[]
wait_paths=collections.Counter();wait_masks=collections.Counter();wait_examples=[];field_paths=collections.Counter()
for file in sorted(case.glob('rank*/failure-round*.json')):
 row=json.loads(file.read_bytes());dest=row['rank'];fields=row.get('output_fields',{});total+=fields.get('hidden_bad_rows',0)
 rounds.append([dest,row['round'],fields.get('hidden_bad_rows'),fields.get('weights_bad_rows'),fields.get('identity_bad_rows')])
 for item in fields.get('first',[]):
  expert,source,token=item['expected_identity'];assert expert//24==dest
  path=classify(dest,source,token)
  paths[path]+=1;offsets[str(item['first_byte'][0])]+=1;field_paths[path+'/'+str(item['matches_mask'])]+=1
  if len(examples)<8:examples.append([dest,source,token,path,*item['first_byte']])
 for record in row.get('urma_wait_timeouts',[]):
  if record[2]!=1:continue
  source,local_expert=record[8],record[9];own=routes[source*512*8:(source+1)*512*8]
  prefix=sum(dest*24<=expert<dest*24+local_expert for expert in own)
  ordinal=record[7]-source*512*8-prefix
  hits=[(position//8,position%8) for position,expert in enumerate(own) if expert==dest*24+local_expert]
  assert 0<=ordinal<len(hits)
  token,lane=hits[ordinal];path=classify(dest,source,token)
  wait_paths[path]+=1;wait_masks[str(record[10])]+=1
  if len(wait_examples)<4:wait_examples.append({'rank':dest,'epoch':record[1],'source':source,'token':token,'expert':local_expert,'path':path,'covered_mask':record[10]})
print(json.dumps({'failure_round_columns':['rank','round','hidden_bad','weights_bad','identity_bad'],'failure_rounds':rounds,'field_paths_by_match_mask':dict(field_paths),'wait_paths':dict(wait_paths),'wait_masks':dict(wait_masks),'wait_examples':wait_examples,'hidden_bad_rows':total,'retained_samples':sum(paths.values()),'paths':dict(paths),'offsets':dict(offsets),'examples':examples},separators=(',',':')))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);a=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 percent=float(a.get('percent',32.5));assert percent in (0.0,32.5)
 tag='32p5' if percent==32.5 else '0'
 revision=a['revision'];assert re.fullmatch('[a-f0-9]{40}',revision);attempt=int(a.get('attempt',1))
 host=a['host'];assert host in ('root@90.90.93.184','root@90.90.93.84','root@90.90.93.188','root@90.90.93.79')
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 command=['python3','-','/root/ubx-ep16-urma-'+revision[:12],f'bs512-full-nda{tag}-urma-{attempt}',str(percent)]
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(command)],input=REMOTE.encode(),capture_output=True,timeout=45)
 Path('ep16-sgl-failure-paths.green.log').write_bytes(r.stdout+r.stderr);assert r.returncode==0,'read retained path samples failed'
 text=json.dumps(json.loads(r.stdout),separators=(',',':'));assert len(text.encode())<4500;print(text)
if __name__=='__main__':main()
