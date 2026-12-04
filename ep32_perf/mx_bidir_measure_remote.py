import pathlib,json,re,hashlib,subprocess,shlex,time,csv,io,sys,statistics,math
def parse(p):
 fs={};cur=None
 for line in p.read_text().splitlines():
  m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
  if m:cur=int(m[1],16);fs[cur]={'name':m[2],'ins':[]};continue
  m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
  if m and cur is not None:fs[cur]['ins'].append((int(m[1],16),re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()))
 return fs

def calls(fs,entry=0):
 vals={};out=[]
 for pc,ins in fs[entry]['ins']:
  op=ins.split()[0];a=[x.strip() for x in ins[len(op):].split(',')];dest=a[0] if a else '';v=None
  try:
   if op=='MOVI':v=int(a[1][1:])
   elif op=='MOVK' and vals.get(dest) is not None:
    shift=int(a[2][1:])*16;v=(vals[dest]&~(65535<<shift))|(int(a[1][1:])<<shift)
   elif op=='MOV':v=pc if a[1]=='PC' else vals.get(a[1])
   elif op.startswith('SHLI'):
    base=vals.get(dest if len(a)==2 else a[1]);v=base<<int(a[-1][1:]) if base is not None else None
   elif op.startswith('ADD.') and vals.get(a[1]) is not None and vals.get(a[2]) is not None:v=vals[a[1]]+vals[a[2]]
   elif op=='VF':
    t=vals.get(dest);name=fs.get(t,{}).get('name','');role=next((k for k in ['ComputeMaxExp','ComputeScale','ComputeFp8Data','VecCopy'] if k in name),'other');out.append({'pc':hex(pc),'target':hex(t) if t is not None else None,'role':role})
  except (IndexError,ValueError):pass
  if dest.startswith('X') and not op.startswith(('ST','CMP','JUMP','SET_FLAG','WAIT_FLAG','PUSH','VF','RLS')):vals[dest]=v
 return out

R=pathlib.Path('/root/tilexr-build-validation/mxfp8-bidir-5401975a34ed-v1');G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1');PAIR=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def review(s):
 b=s['builds'][0];assert s['kernel_abi_bytes']==64 and s['legacy_kernel_abi_bytes']==40 and b['window_requested_ub_bytes']==130624
 cap=json.loads((R/'device-capabilities.json').read_text());assert cap['init_exit']==cap['finalize_exit']==0
 for dev in [8,12]:
  for attr,limit in [(201,32),(204,130624)]:assert any(x['device']==dev and x['attribute']==attr and x['exit']==0 and x['value']>=limit for x in cap['attributes'])
 fs=parse(R/'n2/kernel.disassembly.txt');assert sha(R/'n2/kernel.disassembly.txt')==b['disassembly_sha256'];old=parse(pathlib.Path('/root/tilexr-build-validation/mxfp8-prefetch-e2ca9a5aace8-v1/n2/kernel.disassembly.txt'));quant=[]
 for role in ['ComputeMaxExp','ComputeScale','ComputeFp8Data']:
  prior={tuple(x for pc,x in f['ins']) for f in old.values() if role in f['name']};new={tuple(x for pc,x in f['ins']) for f in fs.values() if role in f['name']};assert prior and prior<=new,'Old quant body removed '+role
  additions=[]
  for n in new-prior:
   candidates=[q for q in prior if len(q)==len(n)];assert candidates
   def swap_mem(x):return x.replace('[S64]','[TMP]').replace('[S66]','[S64]').replace('[TMP]','[S66]')
   matches=[q for q in candidates if tuple(swap_mem(x) for x in n)==q];assert len(matches)==1,'Unexpected arithmetic/round/sat or non-memory change in extra Fp8Data body'
   q=matches[0];diff=[{'index':i,'old':x,'new':y} for i,(x,y) in enumerate(zip(q,n)) if x!=y];assert len(diff)==5
   additions.append({'kind':'source_output_capture_swap','instruction_differences':diff,'counts_unchanged':[7168,14336],'arithmetic_round_sat_unchanged':True})
  quant.append({'role':role,'all_old_bodies_retained':True,'additional_variants':additions})
 addr=next(k for k,f in fs.items() if f['name']=='tilexr_ep_quant_mte_bidirectional$local');a=fs[addr]['ins'];ins=dict(a);vf=calls(fs,addr)
 binding={0x2968:'LD_IO.b32 X20, [X6], #4, #0',0x2cf8:'ZEROEXT.u32 X2, X20',0x2d00:'LD_IO.b32 X5, [X30], #-1540, #0',0x2d7c:'INSERT X20, X5, #0, #31',0x2d80:'PUSH_PB X8, X20, X2, X2',0x39c4:'LD_IO.b32 X8, [X17], #4, #0',0x3d6c:'ZEROEXT.u32 X8, X8',0x3d74:'LD_IO.b32 X7, [X30], #-1540, #0',0x3e04:'INSERT X23, X8, #0, #31',0x3e08:'PUSH_PB X16, X23, X7, X7',0x2d3c:'MOVK X20, #896, #2',0x3db0:'MOVK X23, #896, #2'}
 for pc,text in binding.items():assert ins[pc]==text,'Fp8Data call binding mismatch '+hex(pc)
 for pc,text in [(0x2270,'ADDI X10, X5, #48'),(0x2274,'LDP.b32 X10, X8'),(0x227c,'#56'),(0x22b4,'#128'),(0x22f0,'BLOCKID'),(0x2304,'MOVK X7, #28, #1'),(0x2320,'#32'),(0x2324,'MOVK X5, #1, #1'),(0x2340,'#5'),(0x2358,'BLOCKDIM'),(0x2be8,'SYS_CNT'),(0x3310,'SYS_CNT'),(0x3c24,'SYS_CNT'),(0x4004,'SYS_CNT')]:assert text in ins[pc],hex(pc)
 assert 28*65536==128*14336 and 65536+32==65568
 gm_writes=[pc for pc,x in a if 'MOV_UB_TO_OUT' in x];assert not any(0x2be8<pc<0x3310 for pc in gm_writes),'C loop has unexpected GM write'
 for pc in [0x2a04,0x2a10,0x33a8,0x33b4,0x35dc,0x3608,0x3988,0x3a68,0x3a74,0x4108,0x4114,0x4340]:assert pc in gm_writes
 for pc in [0x2ac0,0x2b7c,0x3454,0x352c,0x3b10,0x3bb8,0x41b8,0x4290]:
  i=next(i for i,(q,x) in enumerate(a) if q==pc);assert 'MOV_OUT_TO_UB_ALIGN_V2.b32' in ins[pc] and any('WAIT_FLAG.MTE2.S' in x for q,x in a[i+1:i+4])
 for pc in [0x2d2c,0x2d74,0x2d9c,0x3da0,0x3dfc,0x3e24]:assert any(int(x['pc'],16)==pc and x['role'].startswith('Compute') for x in vf)
 for pc in [0x2924,0x2e08,0x2e3c,0x2e9c,0x3eac,0x3edc,0x3f2c,0x3f84]:assert any(int(x['pc'],16)==pc and x['role']=='VecCopy' for x in vf)
 source=pathlib.Path(b['build_dir']).parent;header=(source/'src/ep/kernels/tilexr_ep_quant_mte_bidirectional_host.h').read_text();kernel=(source/'src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp').read_text()
 for t in ['sizeof(Args) == 64','core * kRows + token','rank * 23','repeat < 25','repeat >= 5','cores, &r.launch','r.own, dataBytes, 0xa5','r.args.magic = mode * 25 + repeat + 1','Validate(ranks[1 - rank], bytes, cores, false)','Validate(r, bytes, cores, true)']:assert t in header,t
 for t in ['core * 128U * kHidden * 2U','core * 128U * kWireStride','core * (32U + kSendLanes * kWireStride)','poll < 1000000','observed & 0x7fffffffU','localReady + 1024','value = magic | (finish ? 0x80000000U','for (uint32_t token = 0; token < tokens; ++token)']:assert t in kernel,t
 evidence={'sha':s['sha'],'status':'PASS_FOR_STAGED_8_16_32_PROCESSES','device_capabilities':cap,'abi_bytes':64,'legacy_abi_bytes':40,'UB_per_core':130624,'quant_codegen':quant,'generated_entry':'0x2224','ABI_mode_tokens_load':'0x2274 at Args+48;magic Args+56','per_core_partition':{'input_bytes':1835008,'peer_data_bytes':1048576,'timing_witness_bytes':65568,'gate_slot_bytes':32},'C_window':['0x2be8','0x3310'],'AB_window':['0x3c24','0x4004'],'C_no_loop_remote_GM_write':True,'payload_send_AB':'0x3988 generated loop-tail issue','gate_publish_pairs':[['2a04','2a10'],['33a8','33b4'],['3a68','3a74'],['4108','4114']],'gate_poll_MTE2_S_sites':['2ac0','2b7c','3454','352c','3b10','3bb8','41b8','4290'],'C_post_finish_timing_witness':['35dc timing32','3608 witness65536'],'AB_post_finish_timing':'4340 timing32','loop_scope':'Entry rejects tokens!=128; both generated branches retain per-token input/prefetch, quant/pack calls and token loop. C is compiled SendPayload=false and logical quantmode0, not a last-token-only replacement. Loop/gate assembly retained in focus+full disassembly.','barrier_scope':'32B own arrival and peer publication, both disjoint1024B banks polled via GM->UB/MTE2_S; active blockdim-derived core loop,1M poll bound;Arrive accepts same magic withFinish bit;Finish requires exactmagic|bit31. Host poison excludesgate.','host_contract':'Two primary-context threads launch blockdimN; magic1..75; N8 then16 then32; per-launch payload+timing poison, timingmetadata allcores/alllaunches; final A/Ball128/core opposite-rank logical7680bytes,Clast8/core ownlogical7680bytes.','limits':['Vector capacity/UB fit do not alone prove scheduler residency; success requires all requested core timing records and full gate/validation at each stage.','Gate stores/polls outside own Window may perturb cores still timed; no cross-deviceSYS_CNTsubtraction.','C retains pack; no true execution intervals or exact hiding ratio.','Extra30-instruction Fp8Data clone swaps source/output capture locations only: C input fromcurrenttensorX20->X2->S8/S66,outputfromframe[-1540]X5->X20.low->S4/S64;ABinputX8->X23.low->S4/S64,outputsameframe[-1540]X7->S8/S66. Bothscaleinmiddlecapture/work+896. Five memory operands swapped; allotherinstructions/counts/arithmetic/round/sat identical, semanticnotbyteidentity.']}
 (R/'assembly-review.json').write_text(json.dumps(evidence,indent=2));return evidence

def main():
 n=AIV_COUNT;assert n in [8,16,32];s=json.loads((R/'result.json').read_text());expected={8:'BUILT_NEEDS_ASSEMBLY_REVIEW',16:'MEASURED_8',32:'MEASURED_16'}[n];assert s['sha']=='5401975a34ed0bcd6ba95900b3b6a5f36ef9351b' and s['status']==expected,'Read existing receipt; never replay active/unknown/completed stages'
 def save():(R/'result.json').write_text(json.dumps(s,indent=2))
 try:
  s['stage']='audit-'+str(n);save();b=s['builds'][0];source=pathlib.Path(b['build_dir']).parent;mf=json.loads((R/'source-delta-manifest.json').read_text())
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  if n==8:review(s);s['runs']=[];s['assembly_review_passed']=True;save()
  else:
   audit=json.loads((R/'assembly-review.json').read_text());assert audit['sha']==s['sha'] and s['assembly_review_passed'] and len(s['runs'])==([8,16,32].index(n)) and all(x['correctness_passed'] for x in s['runs'])
  work=R/('n'+str(n));work.mkdir();checker=G/'check_npu_status.py';assert sha(checker)=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
  def idle(label):
   p=subprocess.run(['/usr/bin/python3',str(checker),str(PAIR/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(work/(label+'.json')).write_text(p.stdout);s[label+'-'+str(n)+'_exit']=p.returncode;save();assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not idle '+label
  idle('pre');args=['timeout','--signal=TERM','--kill-after=10s','300s',b['artifacts'][0]['path'],b['artifacts'][1]['path'],str(G/'smooth.fp32'),'8','12','--bidirectional-mxfp8',str(n)]
  assert sha(G/'smooth.fp32')=='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e'
  native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\nexec '+shlex.join(args)
  s.update(status='RUNNING',stage='n'+str(n)+'-ABC',experiment_launched=True,last_command=shlex.join(args));run={'aiv_per_rank':n,'status':'LAUNCHING','command':shlex.join(args),'correctness_passed':False};s['runs'].append(run);save();start=time.monotonic()
  with (work/'process.stdout').open('wb') as out,(work/'process.stderr').open('wb') as err:p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native],cwd=work,stdout=out,stderr=err,timeout=330)
  run.update(exit=p.returncode,wall_seconds=time.monotonic()-start,status='EXITED');save();idle('post');stdout=(work/'process.stdout').read_text(errors='replace');stderr=(work/'process.stderr').read_text(errors='replace')
  if p.returncode:s['first_errors']=[x[:350] for x in (stderr+'\n'+stdout).splitlines() if re.search(r'error|failed|mismatch|invalid|exception|trap',x,re.I)][:6];save()
  assert p.returncode==0,'Bidirectional process failed; do not advance stage'
  labels=['A_transfer','B_quant_send','C_quant_pack']
  for label in labels:assert 'BIDIRECTIONAL_CASE_PASS case='+label+' aiv='+str(n) in stderr
  def readcsv(name):
   with (work/name).open(newline='') as f:return list(csv.DictReader(f))
  summary=readcsv('bidir-summary.csv');raw=readcsv('bidir-samples.csv');delta=readcsv('bidir-comparison.csv');assert len(summary)==9 and len(raw)==150*n and len(delta)==1
  groups={}
  for row in raw:
   key=(row['case'],int(row['repeat']),int(row['rank']));core=int(row['core']);assert key[0] in labels and 0<=key[1]<25 and key[2] in [0,1] and int(row['warmup'])==int(key[1]<5) and int(row['aiv_per_rank'])==n and 0<=core<n
   begin=int(row['begin_cycle']);end=int(row['end_cycle']);assert end>begin and end-begin==int(row['window_cycles']);assert core not in groups.setdefault(key,{})
   groups[key][core]=row
  assert len(groups)==150 and all(set(g)==set(range(n)) for g in groups.values())
  spans={};skews={};durations={};acls={}
  for key,g in groups.items():
   starts=[int(x['begin_cycle']) for x in g.values()];ends=[int(x['end_cycle']) for x in g.values()];span=max(ends)-min(starts);assert all(int(x['rank_span_cycles'])==span for x in g.values());spans[key]=span/1000;skews[key]=(max(starts)-min(starts))/1000;durations[key]=[(int(x['end_cycle'])-int(x['begin_cycle']))/1000 for x in g.values()];acls[key]=float(g[0]['acl_us'])
  def close(x,y):assert math.isclose(float(x),float(y),rel_tol=2e-10,abs_tol=2e-8),(x,y)
  for row in summary:
   label=row['case'];rank=row['rank'];assert label in labels and rank in ['0','1','both_proxy'] and int(row['aiv_per_rank'])==n
   if rank=='both_proxy':vals=[max(spans[label,i,0],spans[label,i,1]) for i in range(5,25)];tokens=2*n*128
   else:vals=[spans[label,i,int(rank)] for i in range(5,25)];tokens=n*128
   med=statistics.median(vals);close(row['window_span_mean_us'],statistics.mean(vals));close(row['window_span_median_us'],med);close(row['window_span_min_us'],min(vals));close(row['window_span_max_us'],max(vals));close(row['tokens'],tokens);close(row['tokens_per_second'],tokens/(med*1e-6))
   if label=='C_quant_pack':assert int(row['wire_bytes'])==0 and all(row[x]=='' for x in ['quant_payload_GBps','logical_payload_GBps','wire_GBps'])
   else:
    close(row['wire_bytes'],tokens*8192)
    for col,size in [('quant_payload_GBps',7392),('logical_payload_GBps',7680),('wire_GBps',8192)]:close(row[col],tokens*size/(med*1e-6)/1e9)
  assert {(x['case'],x['rank']) for x in summary}=={(c,r) for c in labels for r in ['0','1','both_proxy']}
  proxy=[x for x in summary if x['rank']=='both_proxy'];m={x['case']:float(x['window_span_median_us']) for x in proxy};close(delta[0]['B_minus_A_us'],m['B_quant_send']-m['A_transfer']);close(delta[0]['auxiliary_R'],(m['B_quant_send']-m['A_transfer'])/m['C_quant_pack'])
  (work/'verification.json').write_text(json.dumps({'sha':s['sha'],'aiv_per_rank':n,'cases_pass':labels,'summary_rows':9,'raw_rows':len(raw),'groups':len(groups),'core_records_per_group':n,'all_summary_math_verified':True,'validation_scope':'A/B final launch all128/core opposite-rank logical7680; Cfinal last8/core ownlogical7680; perlaunch allcore timingmetadata;not every sample fullpayload/notfullwiregap','clock':'1GHz assumed','bandwidth':'decimalGB/s;both_proxy bytes/max(rankspan),not global exact'},indent=2))
  run.update(status='PASS',correctness_passed=True,summary=summary,proxy=proxy,raw_rows=len(raw),comparison=delta[0]);s['status']='PASS' if n==32 else 'MEASURED_'+str(n);save()
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  s['resource_released_after_stage']=n;save()
 except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:500]);save()
 out={'sha':s['sha'],'status':s['status'],'aiv_per_rank':n,'stage':s.get('stage'),'assembly_review_passed':s.get('assembly_review_passed',False),'processes_recorded':len(s.get('runs',[])),'error':s.get('error'),'first_errors':s.get('first_errors',[]),'no_hccl_repeat':True,'no_trace_or_PMU':True}
 if s['status'] in ['PASS','MEASURED_'+str(n)]:
  r=s['runs'][-1];out.update(raw_rows=r['raw_rows'],comparison=r['comparison'],columns=['case','rank','window_span_mean_us','window_span_median_us','window_span_min_us','window_span_max_us','tokens_per_second','quant_payload_GBps','logical_payload_GBps','wire_GBps'],rows=[[x[k] for k in ['case','rank','window_span_mean_us','window_span_median_us','window_span_min_us','window_span_max_us','tokens_per_second','quant_payload_GBps','logical_payload_GBps','wire_GBps']] for x in r['summary']],post_idle_exit=s['post-'+str(n)+'_exit'])
 text=json.dumps(out,separators=(',',':'));assert len(text.encode())<3900;print(text)
 if s['status']=='STOPPED':raise SystemExit(1)
if __name__=='__main__':main()
