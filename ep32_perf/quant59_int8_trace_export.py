"""Validate actual MXFP8 pipe schema, collect INT8 once, normalize and export within green."""
import pathlib,runpy,subprocess,json,hashlib,tarfile,datetime,uuid,shutil
REMOTE=r'''
import pathlib,json,subprocess,os,hashlib,shlex,csv,io,re,time,tarfile,uuid,statistics
R=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
s=json.loads((R/'result.json').read_text());assert s['status']=='MXFP8_PROFILE_NEEDS_SCHEMA' and s['mxfp8_profile']['exit']==0
assert not (R/'int8-collection-receipt.json').exists(),'INT8 already attempted; read receipt instead of replay'
prefix='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES\n'
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def csvlines(text,mode):return [x for x in text.splitlines() if x.startswith(('mode,tokens,',mode+','))]
# Search only this collection's saved text and exported files for application correctness output.
mxout=(R/'pipetimeline-mxfp8.stdout').read_text(errors='replace');mxerr=(R/'pipetimeline-mxfp8.stderr').read_text(errors='replace')
mxlines=csvlines(mxout+'\n'+mxerr,'mxfp8')
mxrows=list(csv.DictReader(io.StringIO('\n'.join(mxlines))))
assert len(mxrows)==1 and mxrows[0]['tokens']=='128','MXFP8 app correctness completion CSV absent; do not start INT8'
assert not re.search(r'mismatch|failed: 507|runtime error',mxout+'\n'+mxerr,re.I)
mxf=list((R/'mxfp8-raw').rglob('trace.json'));assert len(mxf)==1
mx=json.loads(mxf[0].read_text());assert set(['VECTOR','MTE2','MTE3']) <= {x.get('name') for x in mx['traceEvents']}
for a in s['artifacts']+[s['resolved_tile_comm']]:assert digest(pathlib.Path(a['path']))==a['sha256']
smooth=G/'smooth.fp32';assert digest(smooth)==s['smooth_metadata']['sha256']
checker=G/'check_npu_status.py'
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(checker),str(R/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
 (R/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle'
idle('pre_int8_profile')
binary=s['artifacts'][0]['path'];kernel=s['artifacts'][1]['path'];tool='/usr/local/Ascend/cann-9.3.0/tools/msopprof/bin/msopprof'
args=['timeout','--kill-after=10s','300s',tool,'--aic-metrics=PipeTimeline','--kernel-name=tilexr_ep_quant_mte_ablation','--launch-count=1','--launch-skip-before-match=5','--warm-up=0','--replay-mode=application','--output='+str(R/'int8-raw'),binary,kernel,str(smooth),'8','12','--profile-int8']
run={'status':'RUNNING','command':shlex.join(args),'devices':[8,12],'sha':s['sha'],'mxfp8_profile_csv':mxlines}
receipt=R/'int8-collection-receipt.json';receipt.write_text(json.dumps(run,indent=2))
with (R/'pipetimeline-int8.stdout').open('wb') as out,(R/'pipetimeline-int8.stderr').open('wb') as err:
 p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'exec '+shlex.join(args)],cwd=R,stdout=out,stderr=err,timeout=330)
run['exit']=p.returncode
out=(R/'pipetimeline-int8.stdout').read_text(errors='replace');err=(R/'pipetimeline-int8.stderr').read_text(errors='replace')
lines=csvlines(out+'\n'+err,'int8');rows=list(csv.DictReader(io.StringIO('\n'.join(lines))))
passed=p.returncode==0 and len(rows)==1 and rows[0]['tokens']=='128' and not re.search(r'mismatch|failed: 507|runtime error',out+'\n'+err,re.I)
run.update(status='PASS' if passed else 'FAILED',profile_csv=lines,correctness_passed=passed);receipt.write_text(json.dumps(run,indent=2))
idle('post_int8_profile')
assert passed,'INT8 profile did not complete strict app validation: '+(err+'\n'+out)[-500:]
intfiles=list((R/'int8-raw').rglob('trace.json'));assert len(intfiles)==1
E=R/'perfetto';E.mkdir(exist_ok=False)
def union(xs):
 result=[]
 for start,end in sorted(xs):
  if result and start<=result[-1][1]:result[-1][1]=max(result[-1][1],end)
  else:result.append([start,end])
 return result
def length(xs):return sum(b-a for a,b in xs)
def intersect(a,b):
 out=[];i=j=0
 while i<len(a) and j<len(b):
  x=max(a[i][0],b[j][0]);y=min(a[i][1],b[j][1])
  if y>x:out.append([x,y])
  if a[i][1]<b[j][1]:i+=1
  else:j+=1
 return out
summary={'sha':s['sha'],'devices':[8,12],'physical_devices':[8,12],'real_hardware':True,'simulator':False,'tool':'msopprof26.3.0 PipeTimeline application replay','timestamp_unit':'us','timestamp_basis':'Chrome Trace Event ts/dur convention; checked against OpBasicInfo task duration','captures_independent':True,'modes':[],'limitations':['VECTOR includes quantization and packing, not pure quantization.','MTE2 combines input and Smooth loads; no fabricated token ownership.','Observed intersection is pipe interval overlap, not counterfactual saved time or causal masking.','Profiling/application replay may perturb execution; compare only matching8/12 baselines.','Different captures have independent time origins and must not be overlaid as concurrent.']}
for mode,path,application_csv in [('mxfp8',mxf[0],mxlines),('int8',intfiles[0],lines)]:
 obj=json.loads(path.read_text());events=obj['traceEvents'];selected=[x for x in events if x.get('ph')=='X' and x.get('name') in ['SCALAR','VECTOR','MTE2','MTE3']]
 assert all(float(x['dur'])>=0 for x in selected)
 assert len({x.get('pid') for x in selected})==1,'Need per-core union; do not merge cores'
 origin=min(float(x['ts']) for x in selected);end=max(float(x['ts'])+float(x['dur']) for x in selected);span=end-origin
 basic=list(path.parent.glob('OpBasicInfo.csv'));basicrows=[]
 if basic:
  with basic[0].open() as h:basicrows=list(csv.DictReader(h))
 # Current single-core kernel is approximately110/160us, not a simulator timeline.
 assert 10<span<1000,'Timestamp scale inconsistent with known kernel; stop before unit conversion'
 tracks={'VECTOR':1,'MTE2':2,'MTE3':3,'SCALAR':4};converted=[]
 for name,tid in tracks.items():converted.append({'ph':'M','name':'thread_name','pid':1,'tid':tid,'args':{'name':name+(' (quant + pack)' if name=='VECTOR' else '')}})
 for x in selected:
  name=x['name'];converted.append({'ph':'X','name':name,'pid':1,'tid':tracks[name],'ts':float(x['ts'])-origin,'dur':float(x['dur']),'args':{'source_capture':mode,'source_pid':x.get('pid'),'source_tid':x.get('tid')}})
 target=E/(mode+'-pipe.perfetto.json');target.write_text(json.dumps({'displayTimeUnit':'us','traceEvents':converted},indent=2))
 pipes={name:union([(float(x['ts'])-origin,float(x['ts'])-origin+float(x['dur'])) for x in selected if x['name']==name]) for name in tracks}
 overlap=length(intersect(pipes['VECTOR'],pipes['MTE3']));v=length(pipes['VECTOR']);send=length(pipes['MTE3'])
 summary['modes'].append({'mode':mode,'source_trace':str(path.relative_to(R)),'source_profilingType':obj.get('profilingType'),'source_schemaVersion':obj.get('schemaVersion'),'source_displayTimeUnit':obj.get('displayTimeUnit'),'native_events':len(events),'pipe_events':len(selected),'perfetto_events':len(converted),'file':str(target.relative_to(R)),'span_us':span,'union_us':{k:length(vv) for k,vv in pipes.items()},'vector_mte3_intersection_us':overlap,'vector_covered_by_mte3_fraction':overlap/v if v else None,'mte3_covered_by_vector_fraction':overlap/send if send else None,'profile_application_csv':application_csv,'op_basic_info':basicrows})
(E/'overlap-summary.json').write_text(json.dumps(summary,indent=2))
(E/'README.txt').write_text('Real Ascend950PR8->12 PipeTimeline, CANN9.3, msopprof26.3.0. Open each *perfetto.json separately in Perfetto. ts/dur are microseconds. Independent capture origins. VECTOR includes quant+pack. MTE2 input/Smooth not separable. No token labels fabricated. Intersections are observed interval unions, not causal saved time. Raw native trace remains under each mode-raw.\n'+json.dumps(summary,indent=2))
files=[]
for d,dirs,names in os.walk(R):
 for name in names:
  p=pathlib.Path(d)/name
  if p.is_file():files.append((p,p.relative_to(R).as_posix()))
manifest={'sha':s['sha'],'devices':[8,12],'files':[{'path':rel,'bytes':p.stat().st_size,'sha256':digest(p)} for p,rel in files]}
encoded=json.dumps(manifest,indent=2).encode();archive=R.parent/('pipe-timeline-green-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(archive,'w:gz') as tar:
 for p,rel in files:tar.add(p,arcname=rel,recursive=False)
 info=tarfile.TarInfo('export-manifest.json');info.size=len(encoded);tar.addfile(info,io.BytesIO(encoded))
result={'status':'TWO_MODE_PIPE_TRACE_EXPORTED_PACKAGE_READY','archive':str(archive),'archive_sha256':digest(archive),'archive_bytes':archive.stat().st_size,'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'summary':summary}
(R/'delivery-receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=650)
 pathlib.Path('quant59-int8-trace-export.transport.log').write_text(p.stdout+p.stderr)
 assert p.returncode==0,'Read saved collection/delivery receipt before retry: '+p.stderr[-500:]
 result=json.loads(p.stdout)
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test');target=parent/'pipe-timeline'
 if target.exists():target=parent/('pipe-timeline-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
 target.mkdir(parents=True,exist_ok=False);archive=pathlib.Path('pipe-timeline-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with archive.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+result['archive']],stdout=f,stderr=subprocess.PIPE,timeout=240)
 assert p.returncode==0 and digest(archive)==result['archive_sha256']
 actual=pathlib.Path('\\\\?\\'+str(target.resolve()))
 with tarfile.open(archive,'r:gz') as tar:
  for item in tar:
   rel=pathlib.PurePosixPath(item.name);assert not rel.is_absolute() and '..' not in rel.parts and item.isfile()
   f=actual.joinpath(*rel.parts);f.parent.mkdir(parents=True,exist_ok=True)
   with tar.extractfile(item) as src,f.open('xb') as dst:shutil.copyfileobj(src,dst,1048576)
 manifest=actual/'export-manifest.json';assert digest(manifest)==result['manifest_sha256']
 data=json.loads(manifest.read_text());total=0
 for item in data['files']:
  f=actual.joinpath(*pathlib.PurePosixPath(item['path']).parts);assert f.stat().st_size==item['bytes'] and digest(f)==item['sha256'];total+=item['bytes']
 report={'status':'EXPORTED_VERIFIED','destination':str(target),'file_count':len(data['files'])+1,'bytes':total+manifest.stat().st_size,'sha256_verified':True,'summary':result['summary'],'perfetto_files':[str(target/'perfetto'/x) for x in ['mxfp8-pipe.perfetto.json','int8-pipe.perfetto.json']],'raw_data_via_hapi':False}
 pathlib.Path('pipe-timeline-export-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))
if __name__=='__main__':main()
