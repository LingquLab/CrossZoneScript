"""Compare retained first-epoch synthetic payload tails at relay and receiver boundaries; never launch kernels."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import collections,hashlib,json,pathlib,struct,sys
root=pathlib.Path(sys.argv[1]);case=root/sys.argv[2];bs=512
raw=(root/'fixtures/ep16/bs512/expert_ids.bin').read_bytes()
assert hashlib.sha256(raw).hexdigest()=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
routes=struct.unpack('<65536I',raw);snapshots={};metas={};failures={}
for rank in range(16):
 directory=case/f'rank{rank}';meta=json.loads((directory/'tail-boundaries-epoch1.json').read_bytes())
 assert meta['rank']==rank and meta['bs']==bs and meta['epoch']==1
 assert (meta['packet_offset'],meta['record_bytes'],meta['valid_bytes'])==(3680,128,112)
 assert meta['receiver_bytes']==16*bs*8*128 and meta['mirror_offset']==meta['receiver_bytes']
 assert meta['filename']=='tail-boundaries-epoch1.bin'
 data=(directory/meta['filename']).read_bytes();assert len(data)==meta['bytes']==(16*bs*8+4*bs)*128
 snapshots[rank]=data;metas[rank]=meta
 file=directory/'failure-round0.json'
 if file.exists():failures[rank]=json.loads(file.read_bytes())
def pattern(source,token,byte):
 value=(0x9e3779b9*(source+1)&0xffffffff)^(0x85ebca6b)^(0xc2b2ae35*(token+1)&0xffffffff)^(byte*0x27d4eb2d&0xffffffff)
 value^=value>>15;value=value*0x85ebca6b&0xffffffff;value^=value>>13
 return value&255
def expected(source,token):
 return (bytes(pattern(source,token,i) for i in range(3680,3696)),
         struct.pack('<8f',*((1+source+token*8+k)/1024 for k in range(8))),struct.pack('<8I',*([token]*8)))
def check(record,source,token):
 assert len(record)==128
 scales,weights,identity=expected(source,token)
 return [record[:16]==scales,record[16:48]==weights,record[80:112]==identity]
def path(dest,source,token):
 if source==dest:return 'source_local_mem',None
 if source//4==dest//4 or not((source^dest)&2):return 'source_urma_direct',None
 if token%2==0:return 'relay_mem_fullmesh_second',dest//4*4+source%4
 return 'relay_mem_clos_second',source^2
counts=collections.Counter();paths=collections.Counter();examples=[];mirror_seen={};total=0;receiver_bad=0;boundary=collections.Counter();record_states={}
for source in range(16):
 own=routes[source*bs*8:(source+1)*bs*8];hist=collections.Counter(own)
 prefix={}
 for dest in range(16):
  cursor=0
  for expert in range(dest*24,(dest+1)*24):prefix[expert]=cursor;cursor+=hist[expert]
 ordinal=collections.Counter()
 for position,expert in enumerate(own):
  token=position//8;dest=expert//24
  slot=source*bs*8+prefix[expert]+ordinal[expert];ordinal[expert]+=1
  record=snapshots[dest][slot*128:(slot+1)*128];good=check(record,source,token)
  total+=1
  for name,ok in zip(('scales','weights','token'),good):counts[name+'_bad_receiver_rows']+=not ok
  name,relay=path(dest,source,token);relay_good=None
  if relay is not None:
   index=source//4*bs+token;offset=metas[relay]['mirror_offset']+index*128
   relay_good=check(snapshots[relay][offset:offset+128],source,token)
   mirror_seen[(relay,source,token)]=relay_good
  record_states[(dest,expert,source,token)]=(good,relay_good)
  if not all(good):
   receiver_bad+=1;paths[name]+=1
   state='relay_already_bad' if relay_good is not None and not all(relay_good) else ('receiver_bad_after_good_relay' if relay_good is not None else 'receiver_bad_direct_or_local')
   boundary[state]+=1
   if len(examples)<6:
    examples.append(dict(dest=dest,source=source,token=token,expert=expert,relay=relay,path=name,
     receiver_fields_ok=good,relay_fields_ok=relay_good,
     receiver_weights_words=list(struct.unpack('<8I',record[16:48])),receiver_token_words=list(struct.unpack('<8I',record[80:112]))))
mirror_counts=collections.Counter()
for good in mirror_seen.values():
 for name,ok in zip(('scales','weights','token'),good):mirror_counts[name+'_bad_mirror_tokens']+=not ok
failure_counts=collections.Counter();output_boundaries=collections.Counter()
for row in failures.values():
 for key in ('hidden_bad_rows','weights_bad_rows','identity_bad_rows'):failure_counts[key]+=row['output_fields'][key]
 for item in row['output_fields'].get('first',[]):
  expert,source,token=item['expected_identity'];good,relay_good=record_states[(row['rank'],expert,source,token)]
  if all(good):where='output_bad_after_good_receiver_tail'
  elif relay_good is not None and all(relay_good):where='receiver_bad_after_good_relay_tail'
  elif relay_good is not None:where='relay_tail_already_bad'
  else:where='direct_or_local_receiver_tail_bad'
  output_boundaries[where]+=1
output=dict(epoch=1,output_round=0,receiver_rows_checked=total,mirror_tokens_checked=len(mirror_seen),
 fields_order=['scales_tail16','weights32','token32'],receiver_fields=dict(counts),mirror_fields=dict(mirror_counts),
 receiver_bad_rows=receiver_bad,paths=dict(paths),boundaries=dict(boundary),
 ranks_with_round0_failure=sorted(failures),retained_round0_output_totals=dict(failure_counts),
 retained_output_boundaries=dict(output_boundaries),examples=examples,
 timing_note='diagnostic writes perturb timing; epoch1 snapshots do not establish later-round boundary states')
(root/(sys.argv[2]+'-tail-boundaries-analysis.json')).write_text(json.dumps(output))
print(json.dumps(output,separators=(',',':')))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
 revision=args['revision'];assert re.fullmatch('[a-f0-9]{40}',revision)
 host=args['host'];assert host in ('root@90.90.93.84','root@90.90.93.184')
 assert float(args.get('percent',0))==0,'tail-boundary enumeration requires NDA=0'
 attempt=int(args.get('attempt',1));assert 1<=attempt<=99
 root='/root/ubx-ep16-urma-'+revision[:12];label=f'bs512-full-nda0-urma-{attempt}'
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
  shlex.join(['python3','-',root,label])],input=REMOTE.encode(),capture_output=True,timeout=90)
 Path('ep16-tail-boundaries.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0,'read retained tail boundaries failed'
 output=json.dumps(json.loads(result.stdout),separators=(',',':'));assert len(output.encode())<5000
 print(output)
if __name__=='__main__':main()
