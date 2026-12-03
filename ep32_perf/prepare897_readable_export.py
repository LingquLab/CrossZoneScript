import pathlib,runpy,subprocess,json,base64,hashlib,tarfile,shutil,uuid,datetime
REMOTE=r'''
import pathlib,json,hashlib,tarfile,io,uuid,shutil
R=pathlib.Path('/root/tilexr-build-validation/quant-mte-897dee0535b7-mxfp8-instrumented-v1');I=pathlib.Path('/root/tilexr-build-validation/quant-mte-54adde189069-instrumented-warm-v1')
s=json.loads((R/'result.json').read_text());assert s['status']=='PASS' and all(x['correctness_passed'] for x in s['runs'])
readable=R/'readable';readable.mkdir(exist_ok=False);ir=R/'int8-warm54-readable';ir.mkdir(exist_ok=False)
# Relabel only. Neither raw cycles nor any event timing or argument values are changed.
def label(source,target):
 obj=json.loads(source.read_text());original=[e for e in obj['traceEvents'] if e.get('ph')!='M'];ev=[]
 for tid,name in enumerate(['整批起点→最终drain（非发送busy）','逐Token输入提交→量化就绪（含依赖）','逐Token发送提交意图（不是DMA起止）','槽回收等待／完成观测上界']):ev.append({'ph':'M','name':'thread_name','pid':1,'tid':tid,'args':{'name':name}})
 for e in original:
  x=dict(e);args=e.get('args',{});token=args.get('token',args.get('send_token'))
  if e.get('ph')=='X' and e.get('tid')==1:x['name']=f'Token {token} 输入提交→量化就绪（含依赖）'
  elif e.get('ph')=='X' and e.get('tid')==3:x['name']=f'Token {token} 槽回收等待（含事件开销）'
  elif e.get('ph')=='i' and e.get('tid')==2:x['name']=f'Token {token} 发送提交意图（非DMA起止）'
  elif e.get('ph')=='i' and e.get('tid')==3:x['name']=f'Token {token} 完成被观察到（仅上界）'
  ev.append(x)
 assert len(ev)==773
 obj['traceEvents']=ev;target.write_text(json.dumps(obj,ensure_ascii=False,indent=2))
 return len(ev)
label(R/'on/mxfp8_token_trace.perfetto.json',readable/'mxfp8-token-readable.perfetto.json')
label(I/'on/int8_token_trace.perfetto.json',ir/'int8-token-readable.perfetto.json')
for old,new in [('on/int8_token_trace.cycles.json','int8_token_trace.cycles.json'),('summary.json','summary.json'),('result.json','measurement-54-result.json')]:shutil.copy2(I/old,ir/new)
assert (I/'on/int8_token_trace.cycles.json').read_bytes()==(ir/'int8_token_trace.cycles.json').read_bytes()
captures={}
for mode,root,rel,cycles in [('mxfp8',R,'readable/mxfp8-token-readable.perfetto.json','on/mxfp8_token_trace.cycles.json'),('int8',I,'int8-warm54-readable/int8-token-readable.perfetto.json','int8-warm54-readable/int8_token_trace.cycles.json')]:
 captures[mode]={'sha':json.loads((root/'result.json').read_text())['sha'],'raw':json.loads((root/('on/'+mode+'_token_trace.cycles.json')).read_text()),'summary':json.loads((root/'summary.json').read_text()),'perfetto':rel,'cycles':cycles}
html=HTML_TEMPLATE.replace('__CAPTURES__',json.dumps(captures,ensure_ascii=False))
(R/'打开先看.html').write_text(html,encoding='utf-8')
help_root=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
# Only reuse the previously saved help/config evidence; no new tool execution or search.
help_file=help_root/'instr-options-0.txt';help_text=help_file.read_text() if help_file.exists() else ''
cap={'scope':'existing installed tool help/config only','lossless_128_send_recording_guaranteed':False,'per_instruction_completion_semantics_guaranteed':False,'explicit_instr_options':[x.strip() for x in help_text.splitlines() if 'instr-timeline' in x or 'replay-mode' in x],'observed_old_send_records':73,'expected_send_operations':128,'reason':'No documented help/config option establishes full lossless DMA instruction start/completion boundaries. Prior PC trace is incomplete and lacks per-token addresses. Exact MTE[start,end] not established; no MTE busy intervals inferred from observations.'}
(R/'工具能力缺项.json').write_text(json.dumps(cap,ensure_ascii=False,indent=2))
(R/'中文阅读说明.txt').write_text('先打开 打开先看.html：可切换MXFP8/INT8、选Token范围，查看条形与精确表格。MXFP8测量身份897，trace新增V_S会扰动off流水；INT8测量身份54，仅离线改名，未重采。提交→就绪含读入和依赖，不是纯quant执行区间。发送只画提交意图点；回收只画等待和完成观测上界，不连接成DMA busy条。精确每Token MTE执行起止仍不可测。默认1GHz是假设，原始cycle保留。c16异常目录不覆盖。\n',encoding='utf-8')
files=[]
for name in ['result.json','summary.json','README.txt','source-delta-manifest.json','loaded-libraries.log','build.log','pre_off.json','post_off.json','pre_on.json','post_on.json','打开先看.html','中文阅读说明.txt','工具能力缺项.json']:
 p=R/name
 if p.exists():files.append(p)
for name in ['off','on','readable','int8-warm54-readable','exact-candidate-files']:files.extend(p for p in (R/name).rglob('*') if p.is_file())
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
manifest={'mxfp8_measurement_sha':s['sha'],'int8_measurement_sha':captures['int8']['sha'],'formatter_only_for_int8':True,'files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)} for p in files]}
encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();archive=R.parent/('897-readable-green-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(archive,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 item=tarfile.TarInfo('export-manifest.json');item.size=len(encoded);tar.addfile(item,io.BytesIO(encoded))
print(json.dumps({'archive':str(archive),'sha256':digest(archive),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'mxfp8_events':773,'int8_events':773,'source':str(R),'capability':cap}))
'''
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 template=pathlib.Path(__file__).with_name('reader897_template.html').read_text()
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
 code='HTML_TEMPLATE='+repr(template)+'\n'+REMOTE
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=100)
 pathlib.Path('897-readable-export-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-400:]
 pack=json.loads(p.stdout);archive=pathlib.Path('897-readable-'+uuid.uuid4().hex[:10]+'.tar.gz').resolve()
 with archive.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=150)
 assert p.returncode==0 and digest(archive)==pack['sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test/pipe-timeline/per-token');dest=parent/'mxfp8-instrumented897'
 if dest.exists():dest=parent/('mxfp8-instrumented897-'+uuid.uuid4().hex[:8])
 dest.mkdir(parents=True);actual=pathlib.Path('\\\\?\\'+str(dest.resolve()))
 with tarfile.open(archive,'r:gz') as tar:
  for item in tar:
   rel=pathlib.PurePosixPath(item.name);assert item.isfile() and not rel.is_absolute() and '..' not in rel.parts
   p=actual.joinpath(*rel.parts);p.parent.mkdir(parents=True,exist_ok=True)
   with tar.extractfile(item) as src,p.open('xb') as out:shutil.copyfileobj(src,out,1048576)
 mf=actual/'export-manifest.json';assert digest(mf)==pack['manifest_sha256'];manifest=json.loads(mf.read_text(encoding='utf-8'));total=mf.stat().st_size
 for item in manifest['files']:
  p=actual.joinpath(*pathlib.PurePosixPath(item['path']).parts);assert p.stat().st_size==item['bytes'] and digest(p)==item['sha256'];total+=item['bytes']
 report={'status':'EXPORTED_VERIFIED','destination':str(dest),'reader':str(dest/'打开先看.html'),'mxfp8_perfetto':str(dest/'readable/mxfp8-token-readable.perfetto.json'),'int8_perfetto':str(dest/'int8-warm54-readable/int8-token-readable.perfetto.json'),'mxfp8_measurement_sha':manifest['mxfp8_measurement_sha'],'int8_measurement_sha':manifest['int8_measurement_sha'],'int8_recollected':False,'events_each':773,'file_count':len(manifest['files'])+1,'bytes':total,'sha256_verified':True,'exact_mte_boundaries_available':False,'npu_launch':False}
 pathlib.Path('897-readable-export-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))
if __name__=='__main__':main()
