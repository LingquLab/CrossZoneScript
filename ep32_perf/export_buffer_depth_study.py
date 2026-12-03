import pathlib,runpy,subprocess,json,hashlib,tarfile,shutil,uuid,datetime
REMOTE=r'''
import pathlib,json,hashlib,tarfile,io,uuid,shutil,html as htmlmod
R=pathlib.Path('/root/tilexr-build-validation/buffer-depth-e9f295a09fe4-v1');s=json.loads((R/'result.json').read_text())
assert s['status']=='PASS' and s['sha']=='e9f295a09fe49dcf45419e83110d6d12c3e41ff4'
assert len(s['runs'])==12 and all(x['correctness_passed'] and x['exit']==0 for x in s['runs']) and len(s['cases'])==6
captures={};perfetto=[]
for c in s['cases']:
 slots=c['send_slots'];mode=c['mode'];rawpath=R/c['raw_relative'];tracepath=R/c['trace_relative']
 raw=json.loads(rawpath.read_text());trace=json.loads(tracepath.read_text())
 assert raw['send_slots']==slots and trace['metadata']['send_slots']==slots and len(raw['tokens'])==128 and len(trace['traceEvents'])==773
 assert trace['metadata']['cycles_per_second']==1000000000
 summary={'quant_submission_to_ready_us':c['qdur_us'],'send_submission_interval_us':c['send_interval_us'],'trace_start_to_drain_us':c['trace_start_to_drain_us'],'off_event_median_us':c['off_median_us']}
 captures[str(slots)+'-'+mode]={'sha':s['sha'],'send_slots':slots,'us_per_cycle':1e6/trace['metadata']['cycles_per_second'],'raw':raw,'summary':summary,'perfetto':c['trace_relative'],'cycles':c['raw_relative']};perfetto.append(c['trace_relative'])
T=HTML_TEMPLATE
T=T.replace('AIV 单 Token 诊断阅读图','Buffer深度对照 · AIV Token诊断').replace('从一个 AIV 看 Token 的供数与发送提交','发送槽位1／2／8：性能与回收反压对照')
T=T.replace('MXFP8 · 897 实测','MXFP8 · 本轮e9').replace('INT8 · warm54 实测，仅离线改名','INT8 · 本轮e9')
T=T.replace('<section><button id="mx"','<section><label>发送槽数 <select id="slots" onchange="draw()"><option value="1">1</option><option value="2">2</option><option value="8">8</option></select></label><button id="mx"')
T=T.replace("let c=captures[mode],raw=c.raw,first=", "let c=captures[document.getElementById('slots').value+'-'+mode],slots=c.send_slots,raw=c.raw,first=")
T=T.replace('u=x=>(x-raw.start)/1000','u=x=>(x-raw.start)*c.us_per_cycle').replace('/1000','*c.us_per_cycle')
T=T.replace("t.token<120?'Token '+(t.token+8)", "t.token<128-slots?'Token '+(t.token+slots)")
T=T.replace("'测量身份 '+c.sha", "'发送槽 '+slots+' · 测量身份 '+c.sha")
T=T.replace('MXFP8 为观察就绪而新增 V_S，会扰动原流水。','本轮MXFP8 off与trace均恢复了原生SendPacket已有的V_S；trace另有时间戳、事件和UB开销。')
T=T.replace('在 Token N+8 需要同一输出槽时，检查 Token N 的事件；尾部8个 Token 在最后 drain 时检查。','在 Token N+slots 需要同一输出槽时，检查 Token N 的事件；尾部slots个 Token 在最后 drain 时检查。')
T=T.replace('120次稳态槽回收有没有明显阻塞','128-slots次稳态槽回收有没有明显阻塞')
T=T.replace('MXFP8：5次 instrumented 预热 + 1次保留；off 基准单独测量。INT8：复用 warm54 的同样预热后原始记录，没有重新采集。','本轮两模式、三个槽数全部使用统一e9代码分别实测：off为5次预热+20次采样，trace为5次预热+1次保留。没有混用旧MXFP8约111µs数据。1槽仍先量化下一个token再等待槽回收，并非完全串行。')
T=T.replace('c16 的旧异常记录没有删除。','旧实验与异常记录没有覆盖。')
off='<section><h2>先看整体off性能（128 Token，µs）</h2><table><thead><tr><th>slots</th><th>MXFP8中位数 [min,max]</th><th>INT8中位数 [min,max]</th></tr></thead><tbody>'
for slots in [1,2,8]:
 cs={c['mode']:c for c in s['cases'] if c['send_slots']==slots}
 off+='<tr><td>'+str(slots)+'</td>'+''.join('<td>'+str(cs[m]['off_median_us'])+' ['+str(cs[m]['off_min_us'])+', '+str(cs[m]['off_max_us'])+']</td>' for m in ['mxfp8','int8'])+'</tr>'
off+='</tbody></table><p>本轮统一提交e9f295a；MXFP8 off已恢复原生V_S，不能与旧缺V_S的约111µs直接混比。每个配置只有一次基准进程，不是跨轮统计。</p><h2>再看稳态槽回收等待（trace，µs）</h2><table><thead><tr><th>slots / mode</th><th>稳态次数</th><th>中位数</th><th>最大值</th><th>&gt;0.1µs次数</th><th>最后Q_READY→drain</th></tr></thead><tbody>'
for c in s['cases']:
 w=c['steady_reclaim_wait_us'];off+='<tr><td>'+str(c['send_slots'])+' / '+c['mode']+'</td><td>'+str(w['count'])+'</td><td>'+format(w['p50'],'.4f')+'</td><td>'+format(w['max'],'.4f')+'</td><td>'+str(c['steady_waits_over_0_1us'])+'</td><td>'+str(c['last_qready_to_drain_us'])+'</td></tr>'
off+='</tbody></table><p><strong>1槽：</strong>两模式都观察到明显槽回收反压，但下一token量化仍能先进行，不叫fully serial。<strong>2槽：</strong>INT8已接近8槽且无明显回收stall；MXFP8仍有67/126次等待大于0.1µs。<strong>8槽：</strong>两模式稳态等待接近事件开销。这与快MXFP8更需要缓冲、INT8供数较慢的解释一致，但不单独证明8槽MXFP8由发送唯一主导。</p><p class="note">off性能对照与trace等待分析分开看。Q_BEGIN→Q_READY含读入、依赖和量化；发送是提交意图，完成是回收时的观测上界。不能从这些记录生成精确DMA执行条或MTE隐藏比例；off/on边界不同，不作负开销论。频率1GHz仍为产品规则假设。</p></section>'
T=T.replace('<section>',off+'<section>',1)
T=T.replace('__CAPTURES__',json.dumps(captures,ensure_ascii=False))
(R/'先看对照.html').write_text(T,encoding='utf-8')
(R/'中文阅读说明.txt').write_text('先打开 先看对照.html。顶部为本轮统一e9的off性能和trace稳态槽回收等待表，下方切换slots1/2/8及两mode查看Token。原始6份Perfetto与cycles保留在slotsN/mode/trace。MXFP8 off本轮已恢复原生V_S，不混旧111us。1槽仍可下一token量化与前send重叠，不称fullyserial。Q_READY不是纯Vector执行区间，SEND_SUBMIT仅意图，COMPLETION_OBSERVED仅上界；不画精确MTE busy条。最终slots个drain独列在summary，稳态128-slots个。trace含额外事件/时间戳开销、假设1GHz，off/on不同边界，不能负开销论。无新增实验、无重采或指令profiling。\n',encoding='utf-8')
prov=R/'provenance';prov.mkdir(exist_ok=True)
for build in s['builds']:
 slots=build['send_slots'];directory=pathlib.Path(build['build_dir']);d=prov/('slots'+str(slots));d.mkdir(exist_ok=True)
 cache=directory/'CMakeCache.txt'
 info=dict(build);info['cmake_cache_sha256']=hashlib.sha256(cache.read_bytes()).hexdigest();info['slot_cache_line']=[x for x in cache.read_text().splitlines() if x.startswith('TILEXR_ABLATION_SEND_SLOTS:')]
 (d/'configuration.json').write_text(json.dumps(info,indent=2))
 for f in directory.rglob('flags.make'):
  if 'tilexr_quant_mte_ablation.dir' in str(f) or 'tilexr_ep_quant_mte_ablation' in str(f):shutil.copy2(f,d/(f.parent.name+'.flags.make'))
files=[]
for name in ['result.json','summary.json','comparison.csv','README.txt','中文阅读说明.txt','先看对照.html','source-delta-manifest.json']:
 p=R/name;assert p.is_file();files.append(p)
files.extend(p for p in R.glob('*.log') if p.is_file())
files.extend(p for p in R.glob('pre-*.json') if p.is_file());files.extend(p for p in R.glob('post-*.json') if p.is_file())
for name in ['slots1','slots2','slots8','logs','provenance','exact-candidate-files']:files.extend(p for p in (R/name).rglob('*') if p.is_file())
assert len(files)==len(set(files))
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
manifest={'sha':s['sha'],'devices':[8,12],'send_slots':[1,2,8],'correctness_processes':12,'perfetto_files':perfetto,'files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)} for p in files]}
encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();a=R.parent/('buffer-depth-green-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(a,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 item=tarfile.TarInfo('export-manifest.json');item.size=len(encoded);tar.addfile(item,io.BytesIO(encoded))
print(json.dumps({'archive':str(a),'archive_sha256':digest(a),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'perfetto_files':perfetto,'cases':len(s['cases']),'events_each':773,'sha':s['sha']}))
'''
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def main():
 template=pathlib.Path(__file__).with_name('reader897_template.html').read_text()
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
 code='HTML_TEMPLATE='+repr(template)+'\n'+REMOTE
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=120)
 pathlib.Path('buffer-depth-export-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-350:]
 pack=json.loads(p.stdout);a=pathlib.Path('buffer-depth-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with a.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0 and digest(a)==pack['archive_sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test');target=parent/'buffer-depth-study'
 if target.exists():target=parent/('buffer-depth-study-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
 target.mkdir(parents=True);actual=pathlib.Path('\\\\?\\'+str(target.resolve()))
 with tarfile.open(a,'r:gz') as tar:
  for item in tar:
   rel=pathlib.PurePosixPath(item.name);assert item.isfile() and not rel.is_absolute() and '..' not in rel.parts
   f=actual.joinpath(*rel.parts);f.parent.mkdir(parents=True,exist_ok=True)
   with tar.extractfile(item) as src,f.open('xb') as dst:shutil.copyfileobj(src,dst,1048576)
 mf=actual/'export-manifest.json';assert digest(mf)==pack['manifest_sha256'];manifest=json.loads(mf.read_text(encoding='utf-8'));total=mf.stat().st_size
 for row in manifest['files']:
  f=actual.joinpath(*pathlib.PurePosixPath(row['path']).parts);assert f.stat().st_size==row['bytes'] and digest(f)==row['sha256'];total+=row['bytes']
 expected={x['path'] for x in manifest['files']}|{'export-manifest.json'};found={p.relative_to(actual).as_posix() for p in actual.rglob('*') if p.is_file()};assert found==expected
 for relative in manifest['perfetto_files']:
  obj=json.loads(actual.joinpath(*pathlib.PurePosixPath(relative).parts).read_text());assert len(obj['traceEvents'])==773
 result={'status':'EXPORTED_VERIFIED','sha':pack['sha'],'destination':str(target),'reader':str(target/'先看对照.html'),'comparison_csv':str(target/'comparison.csv'),'perfetto_files':[str(target.joinpath(*pathlib.PurePosixPath(x).parts)) for x in manifest['perfetto_files']],'events_each':773,'file_count':len(found),'total_bytes':total,'source_target_sha256_verified':True,'manifest':str(target/'export-manifest.json'),'npu_launch':False,'raw_data_via_hapi':False}
 pathlib.Path('buffer-depth-export-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
