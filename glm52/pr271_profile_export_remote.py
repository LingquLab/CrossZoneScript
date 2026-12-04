"""只读分析本任务的官方 profiler CSV；缺少导出文件时仅执行离线导出，不重跑 kernel。"""
import concurrent.futures,csv,hashlib,json,math,re,statistics,subprocess,time
from pathlib import Path
root=Path(run_directory);node=int(node)
assert root.parent==Path('/root/.cache/tilexr-pr271-f0e03742/build-1/runtime-1/results')
config=json.loads((root/'config.json').read_text());implementation=config['implementation']
CANN=Path('/usr/local/Ascend/cann-9.2.0')
def one(rank):
 profile=root/'profiles'/('rank-'+str(rank));assert profile.is_dir(),'Profiler raw directory missing'
 files=sorted(profile.glob('**/op_summary*.csv'));export=None
 if not files:
  log=root/('export-rank-'+str(rank)+'.log')
  with log.open('wb') as stream:
   p=subprocess.run([str(CANN/'bin/msprof'),'--export=on','--output='+str(profile)],stdout=stream,stderr=subprocess.STDOUT,timeout=240)
  export={'exit':p.returncode,'log':str(log)}
  assert p.returncode==0,'Offline official profiler export failed; preserve raw data'
  files=sorted(profile.glob('**/op_summary*.csv'))
 assert files,'Official export produced no op_summary CSV; inspect saved exporter output'
 summaries=[];matched=[];seen=set()
 for path in files:
  with path.open(newline='',encoding='utf-8-sig') as stream:
   reader=csv.DictReader(stream);headers=list(reader.fieldnames or []);rows=list(reader)
  assert len(rows)<50000
  keys=[k for k in headers if re.search(r'(kernel|op).*(name|type)|task.?type',k,re.I)]
  duration=next((k for k in headers if re.search(r'^task.?duration.*(?:us|μs)',k,re.I)),None)
  assert duration,'Unrecognized official duration column: '+repr(headers)
  groups={}
  for row in rows:
   identity=' | '.join(row.get(k,'') for k in keys)
   value=float(row[duration]);assert math.isfinite(value) and value>=0
   groups.setdefault(identity,[]).append(value)
   if implementation=='tilexr':selected='tilexr_alltoall_mem_kernel' in identity.lower()
   else:selected='aivkernel' in identity.lower() or ('alltoall' in identity.lower() and 'aiv' in identity.lower())
   if selected:
    assert value>0,'Selected kernel has invalid zero duration'
    identity_key=json.dumps(row,sort_keys=True)
    if identity_key in seen:continue
    seen.add(identity_key)
    matched.append({'duration_us':value,'identity':identity,'row_index':len(matched),'start':{k:row[k] for k in headers if re.search(r'(start|task.?id|stream.?id)',k,re.I)}})
  summaries.append({'csv':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'headers':headers,'rows':len(rows),'groups':[{'identity':k,'count':len(v),'mean_us':statistics.mean(v),'min_us':min(v),'max_us':max(v)} for k,v in sorted(groups.items())[:12]]})
 # Full rows remain on the protected server; summaries contain only benchmark metadata.
 data={'rank':rank,'implementation':implementation,'matched_samples':len(matched),'csv_files':summaries,'offline_export':export}
 if implementation=='tilexr':
  assert len(matched)==20,'Expected exactly 20 profiled PR271 kernels after 20 unprofiled warmups'
  data.update(kernel_mean_us=statistics.mean(x['duration_us'] for x in matched),kernel_min_us=min(x['duration_us'] for x in matched),kernel_max_us=max(x['duration_us'] for x in matched))
 else:assert len(matched)>=40,'AIV kernel path not confirmed for all warmup/measured calls'
 (root/('kernel-samples-rank-'+str(rank)+'.json')).write_text(json.dumps({'summary':data,'samples':matched},indent=2))
 return data
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,range(node*8,node*8+8)))
contracts=[]
if implementation=='hccl':
 source=CANN/'tools/hccl_test/opbase_test/hccl_alltoall_rootinfo_test.cc'
 text=source.read_text()
 contracts=[{'line':index,'text':line.strip()} for index,line in enumerate(text.splitlines(),1) if re.search(r'for \(int|HcclAlltoAll\(|if \(check',line)][:8]
result={'status':'PASS','source_timing_and_check_statements':contracts,'read_only_benchmark':True,'kernel_launch':False,'implementation':implementation,'node':node,'ranks':rows}
(root/('profile-analysis-node-'+str(node)+'.json')).write_text(json.dumps(result,indent=2))
print(json.dumps(result))
