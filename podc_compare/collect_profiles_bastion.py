"""Collect verified native profiles and merge same-round traces; never launch NPU work."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import csv,gzip,hashlib,io,json,pathlib,statistics,subprocess,tarfile,zipfile
ROOT=pathlib.Path(__file__).parent
HOSTS=['7.248.102.'+str(n) for n in range(57,65)]

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def command(argv,timeout=60,input=None):
 p=subprocess.run(argv,input=input,capture_output=True,text=True,timeout=timeout);assert p.returncode==0,p.stderr[-1000:];return p.stdout

def main():
 raise RuntimeError('Disabled by user: never gather or merge all-rank profiling; collect only Rank0.')
 state=json.loads((ROOT/'benchmark-state.json').read_text());assert state['pass_'] and len(state['cases'])==8
 out=ROOT/'profiling';out.mkdir(exist_ok=True);profiles=[c for c in state['cases'] if c['mode']=='profile'];assert len(profiles)==4
 records={}
 for case in profiles:
  nodes=json.loads((ROOT/(case['run_id']+'-records.json')).read_text());rows=[r for node in nodes for r in node['rows']]
  assert len(rows)==64 and all(r['pass_'] for r in rows)
  records[case['run_id']]=sorted(rows,key=lambda r:r['rank'])
 def collect(index):
  host=HOSTS[index];items=[]
  for case in profiles:
   for row in records[case['run_id']][index*8:(index+1)*8]:items.append(dict(run_id=case['run_id'],branch=case['branch'],bs=case['bs'],rank=row['rank'],zip=row['trace_zip'],sha256=row['trace_zip_sha256']))
  code='''import hashlib,json,pathlib,tarfile
root=pathlib.Path(ROOT_VALUE);items=ITEMS_VALUE;target=root/('profiles-node'+str(NODE_VALUE)+'.tar')
with tarfile.open(target,'w') as archive:
 for row in items:
  path=pathlib.Path(row['zip']);assert path.is_relative_to(root) and hashlib.sha256(path.read_bytes()).hexdigest()==row['sha256']
  prefix=row['branch']+'-bs'+str(row['bs'])
  archive.add(path,arcname=prefix+'/'+path.name,recursive=False)
  record=root/'results'/row['run_id']/('rank%04d.json'%row['rank']);archive.add(record,arcname=prefix+'/'+record.name,recursive=False)
print(json.dumps(dict(path=str(target),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),bytes=target.stat().st_size)))
'''.replace('ROOT_VALUE',repr(str(ROOT))).replace('ITEMS_VALUE',repr(items)).replace('NODE_VALUE',str(index))
  wrapper='import subprocess,sys\np=subprocess.run(["docker","exec","-i","deepep_test","python3","-"],input='+repr(code)+',capture_output=True,text=True,timeout=100)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
  r=json.loads(command(['ssh','-T','-o','BatchMode=yes','root@'+host,'python3 -'],120,input=wrapper))
  command(['ssh','-o','BatchMode=yes','root@'+host,'docker cp deepep_test:'+r['path']+' '+r['path']],60)
  local=out/('node'+str(index)+'.tar');command(['scp','-o','BatchMode=yes','root@'+host+':'+r['path'],str(local)],90);assert sha(local)==r['sha256']
  return dict(node=index,host=host,path=str(local),sha256=r['sha256'],bytes=r['bytes'])
 with ThreadPoolExecutor(max_workers=8) as pool:node_archives=list(pool.map(collect,range(8)))
 bundle=out/'podc-m256-m128-64p-bs256-bs1024-profiles.zip';cases=[]
 with zipfile.ZipFile(bundle,'w',compression=zipfile.ZIP_STORED) as archive:
  for case in profiles:
   prefix=case['branch']+'-bs'+str(case['bs']);merged=out/(prefix+'-rank64-trace.json.gz');ranks=set();reference=None;count=0;metadata_parts={}
   with gzip.open(merged,'wt',encoding='utf-8',compresslevel=3) as dest:
    dest.write('{"traceEvents":[');comma=False
    for node in node_archives:
     with tarfile.open(node['path']) as incoming:
      for row in records[case['run_id']][node['node']*8:(node['node']+1)*8]:
       member=prefix+'/rank%04d_profile.zip'%row['rank'];payload=incoming.extractfile(member).read();assert hashlib.sha256(payload).hexdigest()==row['trace_zip_sha256']
       archive.writestr('profiles/'+member,payload)
       record_member=prefix+'/rank%04d.json'%row['rank'];archive.writestr('records/'+record_member,incoming.extractfile(record_member).read())
       with zipfile.ZipFile(io.BytesIO(payload)) as rank_zip:
        trace=json.loads(rank_zip.read('rank%04d_timer.json'%row['rank']))
        if row['rank']==case['reference_measured_call']['rank']:
         with rank_zip.open('rank%04d_timer.csv'%row['rank']) as stream:
          for value in csv.DictReader(io.TextIOWrapper(stream,encoding='utf-8')):
           if int(value['core'])==row['profile']['last_finishing_aic_core'] and value['lane']=='AIV0' and value['family'].startswith('AIV_METADATA'):
            metadata_parts[value['family']]=(int(value['end_cycle'])-int(value['start_cycle']))/1000
       metadata=trace['metadata'];ref=metadata['clock_alignment']['reference_cycle']
       if reference is None:reference=ref
       assert ref==reference and metadata['clock']=='rank0-calibrated'
       assert abs(metadata['kernel_span_us']-row['profile']['kernel_span_us'])<1e-6
       for event in trace['traceEvents']:
        if comma:dest.write(',')
        json.dump(event,dest,separators=(',',':'));comma=True;count+=1
       ranks.add(row['rank'])
    assert ranks==set(range(64))
    dest.write('],"metadata":');json.dump(dict(branch=case['branch'],commit=case['commit'],bs=case['bs'],world=64,trace_iteration=50,clock='rank0-calibrated',reference_cycle=reference,trace_event_count=count,raw_native_event_count=case['total_native_events']),dest,separators=(',',':'));dest.write('}')
   archive.write(merged,arcname='merged/'+merged.name)
   windows=[]
   critical=case['reference_measured_call']['rank']
   for row in records[case['run_id']]:
    f={v['family']:v for v in row['profile']['families']}
    begin=min(f[name]['first_us'] for name in ['AIV_COMBINE_ISSUE','AIV_REDUCE_ISSUE'] if name in f)
    end=f['AIV_OUTPUT_SYNC']['last_us'];windows.append((row['rank'],end-begin))
   if all(k in metadata_parts for k in ['AIV_METADATA_ROUTE_SCAN','AIV_METADATA_SEND','AIV_METADATA_RECV_PREFIX']):assert abs(sum(metadata_parts[k] for k in ['AIV_METADATA_ROUTE_SCAN','AIV_METADATA_SEND','AIV_METADATA_RECV_PREFIX'])-metadata_parts['AIV_METADATA'])<1e-6
   cases.append(dict(reference_metadata_aiv0_core=case['reference_measured_call']['profile']['last_finishing_aic_core'],reference_metadata_partition_us=metadata_parts,branch=case['branch'],bs=case['bs'],run_id=case['run_id'],ranks=len(ranks),merged_trace=str(merged),merged_bytes=merged.stat().st_size,merged_sha256=sha(merged),combine_envelope_us=dict(median_rank_us=statistics.median(v for _,v in windows),max_rank_us=max(v for _,v in windows),reference_rank=critical,reference_rank_us=dict(windows)[critical],semantics='First combine issue/reduce through final output synchronization; overlaps GMM and polling.')))
  archive.writestr('benchmark-state.json',json.dumps(state,indent=2))
  archive.writestr('collection-summary.json',json.dumps(cases,indent=2))
 result=dict(stage='profiling_artifacts_collected',pass_=True,observed_at_utc=datetime.now(timezone.utc).isoformat(),profile_cases=cases,trace_rank_count_per_case=64,total_rank_profiles=256,total_native_events=sum(c['total_native_events'] for c in profiles),archive=str(bundle),archive_bytes=bundle.stat().st_size,archive_sha256=sha(bundle),npu_operator_launched=False,test_relaunched=False)
 (out/'collection-state.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
