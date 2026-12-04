"""Validate matched-input device windows and schema2 traces, after static gates."""
import pathlib,json,hashlib,subprocess,shlex,time,re,csv,io,shutil,statistics
R=pathlib.Path('/root/tilexr-build-validation/quant-transfer-unified-64cb2827b784-v1')
G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def fit(points):
 xs=[x for x,y in points];ys=[y for x,y in points];xm=statistics.mean(xs);ym=statistics.mean(ys);slope=sum((x-xm)*(y-ym) for x,y in points)/sum((x-xm)**2 for x in xs);intercept=ym-slope*xm
 residuals=[{'tokens':x,'observed_us':y,'fitted_us':intercept+slope*x,'residual_us':y-intercept-slope*x} for x,y in points];sse=sum(x['residual_us']**2 for x in residuals);sst=sum((y-ym)**2 for y in ys)
 return {'slope_us_per_token':slope,'intercept_us':intercept,'r_squared':1-sse/sst if sst else None,'max_abs_residual_us':max(abs(x['residual_us']) for x in residuals),'residuals':residuals}
def stats(values):
 v=sorted(values)
 def pct(p):
  a=(len(v)-1)*p;i=int(a);return v[i]+(v[min(i+1,len(v)-1)]-v[i])*(a-i)
 return {'count':len(v),'min':v[0],'mean':statistics.mean(v),'p50':pct(.5),'p90':pct(.9),'p99':pct(.99),'max':v[-1]}
def main():
 s=json.loads((R/'result.json').read_text());assert s['sha']=='64cb2827b784e49608d194a2d87d48f31c54b832' and s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW' and not s['experiment_launched']
 shutil.copy2(R/'result.json',R/'build-result.before-run.json')
 def save():(R/'result.json').write_text(json.dumps(s,indent=2))
 source=pathlib.Path(s['build_dir']).parent
 native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\n'
 try:
  artifacts=s['artifacts']['ablation'];assert len(artifacts)==3
  for x in artifacts:assert sha(pathlib.Path(x['path']))==x['sha256']
  asm=R/'ablation.disassembly.txt';assert sha(asm)==s['assembly']['ablation']['disassembly_sha256'];ins={}
  for line in asm.read_text().splitlines():
   m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
   if m:ins[int(m[1],16)]=m[2].strip()
  for pc,word in [(0x4dc,'X23, #7'),(0x734,'X2, #5'),(0x738,'X5, X2'),(0x744,'X5, X23'),(0x748,'0x750'),(0x758,'#28672'),(0x764,'MOV_OUT_TO_UB_ALIGN_V2.b32'),(0x6d8,'#14336'),(0x6e8,'MOV_OUT_TO_UB_ALIGN_V2.b8'),(0x710,'#14336'),(0x720,'MOV_OUT_TO_UB_ALIGN_V2.b16'),(0x794,'BAR.ALL'),(0x79c,'WAIT_FLAG.MTE2.S'),(0x7a8,'WAIT_FLAG.V.S'),(0x7ac,'SYS_CNT'),(0x7b8,'SET_FLAG.S.V'),(0x7bc,'WAIT_FLAG_V.S'),(0x1858,'WAIT_FLAG.MTE3.S'),(0x185c,'SYS_CNT'),(0x1290,'#14336'),(0x12ac,'MOV_OUT_TO_UB_ALIGN_V2.b8'),(0x12ec,'#28672'),(0x12f8,'MOV_OUT_TO_UB_ALIGN_V2.b32'),(0x1f08,'#28672'),(0x1f14,'MOV_OUT_TO_UB_ALIGN_V2.b32')]:assert word in ins[pc],'Static gate mismatch '+hex(pc)
  ks=(source/'src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp').read_text();hs=(source/'src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp').read_text()
  assert 'RunQuantMte<false, true>(input, smooth, remote, tokens, mode - 4, trace);' in ks
  assert 'pipe.InitBuffer(traceBuffer, 6176);' in ks and 'stamps.SetValue(770, 0);' in ks and 'stamps.SetValue(771, 0);' in ks
  assert 7168*16+32+7680+8192*8+6176==194112<190*1024
  assert 'std::vector<uint64_t> stamps(772);' in hs and 'schema_version\\\":2' in hs
  review={'sha':s['sha'],'window_mode_mapping':'C++ normalizes4..7 to0..3. Optimizer keeps original mode in X5: compares5/7 for logicalINT8 1/3; X23=7@4dc, mode7 branch744/748 reaches28672B Smooth load764. No DCE of unused transfer Smooth.','window_input_loads':{'prequant14336B':'6d8 descriptor14336,6e4 field56,6e8 .b8 GM->UB','BF1614336B':'710 descriptor14336,71c field56,720 .b16','Smooth28672B':'758 descriptor28672,75c field112,764 .b32; originalmode5/7 both enter'},'other_specializations':'trace .b8 input12ac descriptor14336@1290, Smooth12f8 descriptor28672@12ec; regular Smooth1f14 descriptor28672@1f08 retained.','window_boundaries':'DeQue774/778, first-token guard770, BAR.ALL794/MTE2_S79c/V_S7a8 -> SYS_CNT7ac -> S_V7b8/7bc; finalMTE3_S1858 -> SYS_CNT185c.','trace_schema':2,'trace_words':772,'fields_per_token':6,'trace_bytes':6176,'trace_ub_bytes':194112,'ub_limit_bytes':194560,'window_and_trace_separate':True,'limits':['Memory byte volume matches, queueFree positions and dependency paths do not.','Trace T2 adds V_S and event/timestamp operations; not the nontrace primary window.','T3 is submission intent; T4 delayed completion observation upper bound, not actual DMA busy interval.']}
  (R/'assembly-review.json').write_text(json.dumps(review,indent=2));s['assembly_review_passed']=True;save()
  pair=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1');qual=json.loads((pair/'result.json').read_text())['hccl_qualification'];assert qual['exit']==0 and qual['devices']==[8,12] and len(qual['checks'])==8;s['reused_subset_hccl']=str(pair/'result.json')
  smooth=G/'smooth.fp32';assert sha(smooth)=='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e';s['smooth_metadata']=json.loads((G/'smooth.metadata.json').read_text())
  checker=G/'check_npu_status.py';assert sha(checker)=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
  def idle(name):
   p=subprocess.run(['/usr/bin/python3',str(checker),str(pair/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(R/(name+'.json')).write_text(p.stdout);s[name+'_exit']=p.returncode;save();assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle'
  def run(name,args):
   work=R/name;work.mkdir();idle('pre-'+name);s.update(status='RUNNING',stage=name,experiment_launched=True,last_command=shlex.join(args));save();start=time.monotonic()
   with (R/'logs'/(name+'.stdout')).open('wb') as out,(R/'logs'/(name+'.stderr')).open('wb') as err:p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'exec '+shlex.join(args)],cwd=work,stdout=out,stderr=err,timeout=210)
   out=(R/'logs'/(name+'.stdout')).read_text(errors='replace');err=(R/'logs'/(name+'.stderr')).read_text(errors='replace');row={'stage':name,'exit':p.returncode,'wall_seconds':time.monotonic()-start,'command':shlex.join(args),'correctness_passed':False};s['runs'].append(row);save()
   if p.returncode:s['first_errors']=[x[:500] for x in (err+'\n'+out).splitlines() if re.search(r'error|failed|invalid|mismatch|exception',x,re.I)][:12];save()
   assert p.returncode==0,'Runtime/numerics failed '+name
   assert 'int8_version=V0 send_slots=8' in err,'Runtime macro identity mismatch'
   return work,row,out,err
  binary=pathlib.Path(artifacts[0]['path']);kernel=pathlib.Path(artifacts[1]['path']);command=['timeout','--kill-after=10s','180s',str(binary),str(kernel),str(smooth),'8','12']
  s['runs']=[];s['window_cases']=[];s['trace_summaries']=[];s['clock']={'cycles_per_second':1000000000,'frequency_source':'assumed_product_rule_1GHz'};s['study']={'slots':8,'int8_version':'V0','abi_bytes':40,'tokens':[16,32,64,128],'window_warmup':5,'window_samples':20,'trace_warmup':5,'trace_retained':1,'matched_input_bytes_per_token':14336,'int8_smooth_bytes_per_token':28672,'wire_bytes_per_token':8192,'trace_schema':2}
  work,row,out,err=run('check-int8',command+['--check-int8']);assert 'INT8_NUMERICS_PASS version=V0 tokens=16' in out,'Boundary check marker missing';row['correctness_passed']=True;save();idle('post-check-int8')
  for fmt,kind,mode,flag in [('mxfp8','on',4,'--window-quant-mxfp8'),('mxfp8','off',6,'--window-transfer-mxfp8'),('int8','on',5,'--window-quant-int8'),('int8','off',7,'--window-transfer-int8')]:
   name='window-'+fmt+'-'+kind;work,row,out,err=run(name,command+[flag]);label=fmt+('_matched_input_transfer' if kind=='off' else '');lines=[x for x in out.splitlines() if x.startswith(('mode,tokens,',label+','))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))))
   assert len(rows)==4 and [int(x['tokens']) for x in rows]==[16,32,64,128] and 'assumed_product_rule_1GHz' in err,'Window output identity failed'
   for x in rows:
    assert x['mode']==label and int(x['wire_bytes'])==int(x['tokens'])*8192 and float(x['window_cycles_min'])>0
    assert abs(float(x['window_assumed_us_median'])-float(x['window_cycles_median'])/1000)<1e-7
    s['window_cases'].append({'format':fmt,'kind':kind,'kernel_mode':mode,'mode':label,'tokens':int(x['tokens']),'wire_bytes':int(x['wire_bytes']),**{k:float(v) for k,v in x.items() if k not in ['mode','tokens','wire_bytes']},'correctness_passed':True})
   (work/'raw-host-output.csv').write_text('\n'.join(lines)+'\n');row.update(correctness_passed=True,csv=lines);save();idle('post-'+name)
  deltas=[];fits=[]
  for fmt in ['mxfp8','int8']:
   cs={(x['kind'],x['tokens']):x for x in s['window_cases'] if x['format']==fmt};fitrow={'format':fmt}
   for n in [16,32,64,128]:
    a=cs['on',n];b=cs['off',n];wd=a['window_assumed_us_median']-b['window_assumed_us_median'];ad=a['acl_total_init_included_us_median']-b['acl_total_init_included_us_median'];deltas.append({'format':fmt,'tokens':n,'on_window_us':a['window_assumed_us_median'],'off_window_us':b['window_assumed_us_median'],'window_delta_us':wd,'window_delta_per_token_us':wd/n,'on_acl_us':a['acl_total_init_included_us_median'],'off_acl_us':b['acl_total_init_included_us_median'],'acl_delta_us':ad,'acl_delta_per_token_us':ad/n})
   for metric,key in [('device','window_assumed_us_median'),('acl','acl_total_init_included_us_median')]:
    a=fit([(n,cs['on',n][key]) for n in [16,32,64,128]]);b=fit([(n,cs['off',n][key]) for n in [16,32,64,128]]);fitrow[metric]={'on':a,'off':b,'slope_difference_us_per_token':a['slope_us_per_token']-b['slope_us_per_token'],'difference_128_32_us_per_token':((cs['on',128][key]-cs['on',32][key])-(cs['off',128][key]-cs['off',32][key]))/96}
   fits.append(fitrow)
  s['window_deltas']=deltas;s['window_fits']=fits
  for name,rows in [('window-cases.csv',s['window_cases']),('window-comparison.csv',deltas)]:
   with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
  (R/'window-fits.json').write_text(json.dumps(fits,indent=2));save()
  for fmt,kind,mode,flag in [('mxfp8','on',0,'--trace-mxfp8'),('mxfp8','off',2,'--trace-transfer-mxfp8'),('int8','on',1,'--trace-int8'),('int8','off',3,'--trace-transfer-int8')]:
   name='trace-'+fmt+'-'+kind;work,row,out,err=run(name,command+[flag]);assert fmt.upper()+'_TRACE_PASS tokens=128' in out,'Trace correctness marker missing'
   prefix=fmt+('_matched_transfer_token_trace' if kind=='off' else '_token_trace');rawpath=work/(prefix+'.cycles.json');perfpath=work/(prefix+'.perfetto.json');raw=json.loads(rawpath.read_text());perf=json.loads(perfpath.read_text());meta=perf['metadata']
   assert raw['schema_version']==meta['schema_version']==2 and raw['logical_mode']==meta['logical_mode']==mode and raw['send_slots']==meta['send_slots']==8 and raw['int8_version']==meta['int8_version']=='V0'
   assert meta['cycles_per_second']==1000000000 and meta['frequency_source']=='assumed_product_rule_1GHz'
   records=raw['tokens'];assert len(records)==128 and [x['token'] for x in records]==list(range(128)) and len(perf['traceEvents'])==902
   for t in records:
    fields=['q_begin','q_ready','payload_ready','send_submit','slot_wait_begin','completion_observed'];values=[t[x] for x in fields];assert values==sorted(values) and raw['start']<=values[0]<=values[-1]<=raw['drain']
   scale=1e-3;q=[(x['q_ready']-x['q_begin'])*scale for x in records];prep=[(x['payload_ready']-x['q_ready'])*scale for x in records];intent=[(x['send_submit']-x['payload_ready'])*scale for x in records];wait=[(x['completion_observed']-x['slot_wait_begin'])*scale for x in records];gaps=[(records[i]['send_submit']-records[i-1]['send_submit'])*scale for i in range(1,128)]
   summary={'format':fmt,'kind':kind,'logical_mode':mode,'schema_version':2,'tokens':128,'trace_events':len(perf['traceEvents']),'trace_start_to_drain_us':(raw['drain']-raw['start'])*scale,'input_quant_to_ready_us':stats(q),'payload_preparation_including_reclaim_us':stats(prep),'payload_ready_to_submit_intent_us':stats(intent),'send_submission_interval_us':stats(gaps),'steady_reclaim_wait_us':stats(wait[:120]),'tail_drain_wait_us':stats(wait[120:]),'steady_waits_over_0_1us':sum(x>.1 for x in wait[:120]),'tail_tokens':[{'token':i,'wait_us':wait[i]} for i in range(120,128)],'last_payload_ready_to_drain_us':(raw['drain']-records[-1]['payload_ready'])*scale,'raw_relative':rawpath.relative_to(R).as_posix(),'perfetto_relative':perfpath.relative_to(R).as_posix(),'clock':meta,'limitations':['Trace-only V_S at T1/T2 and timestamps/events perturb execution; never substitute trace window for primary device window.','T1-T0 includes input/quant/dependencies; T2-T1 includes reclaim and pack, not pure Vector execution.','T3 submission intent, T4 delayed completion upper bound; no T3->T4 DMA busy interval.']}
   s['trace_summaries'].append(summary);(work/'summary.json').write_text(json.dumps(summary,indent=2));row['correctness_passed']=True;save();idle('post-'+name)
  assert len(s['runs'])==9 and len(s['window_cases'])==16 and len(s['trace_summaries'])==4 and all(x['correctness_passed'] for x in s['runs'])
  manifest=json.loads((R/'source-delta-manifest.json').read_text())
  for x in manifest['files']:assert sha(source/x['path'])==x['sha256'],'Source changed during task'
  for x in artifacts:assert sha(pathlib.Path(x['path']))==x['sha256'],'Binary changed during task'
  s['limitations']=['Primary device window begins after the first input+Smooth readiness and ends after finalMTE3_S; first-token input excluded, later-token input included.','ACL total includes init,first input and timing-copyout; report separately.','Matched input14336B andINT8Smooth28672B per token do not make queueFree positions or dependency paths identical.','Window and trace are separate launches; trace T2 completion V_S and timestamps perturb timing.','T3 is submission intent; T4 upper bound only, no precise DMA execution interval/hidden fraction.','1GHz assumed_product_rule_1GHz with raw-cycle aggregates and trace records retained.','Window Host CSV contains20-sample aggregates only; no per-sample raw timestamps fabricated.','Single process perCLI; fits/residuals are not confidence intervals or repeated cross-run statistics.']
  (R/'summary.json').write_text(json.dumps({k:s[k] for k in ['sha','devices','study','clock','window_cases','window_deltas','window_fits','trace_summaries','limitations']},indent=2));s.update(status='PASS',experiment_exit=0);save()
 except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:500]);save()
 brief={k:v for k,v in s.items() if k not in ['assembly','source_composition','previous_artifacts','smooth_metadata']}
 if 'window_fits' in brief:brief['window_fits']=[{'format':x['format'],**{k:{'slope_difference_us_per_token':x[k]['slope_difference_us_per_token'],'difference_128_32_us_per_token':x[k]['difference_128_32_us_per_token'],'on_max_abs_residual_us':x[k]['on']['max_abs_residual_us'],'off_max_abs_residual_us':x[k]['off']['max_abs_residual_us']} for k in ['device','acl']}} for x in s['window_fits']]
 print(json.dumps(brief))
if __name__=='__main__':main()
