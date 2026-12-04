"""Validate prefetch generated scheduling, then two authorized Window processes only."""
import pathlib,json,hashlib,re,subprocess,shlex,time,csv,io,sys,shutil
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-prefetch-e2ca9a5aace8-v1');G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1');PAIR=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 s=json.loads((R/'result.json').read_text());assert s['sha']=='e2ca9a5aace806ec6112fb0d0faee420cb4e7903' and not s['experiment_launched'] and not s.get('runs'),'Inspect receipt; unknown or launched work must never replay'
 if s['status']=='STOPPED':
  assert s.get('error')=='AssertionError: Unknown next-token guard','Different failure; do not resume automatically'
  shutil.copy2(R/'result.json',R/'parser-failure-before-resume.json');s['status']='BUILT_NEEDS_ASSEMBLY_REVIEW';s.pop('error',None)
 assert s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW'
 if not (R/'build-result.before-measure.json').exists():shutil.copy2(R/'result.json',R/'build-result.before-measure.json')
 def save():(R/'result.json').write_text(json.dumps(s,indent=2))
 native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\n'
 try:
  b=s['builds'][0];assert b['input_buffers']==2 and b['mxfp8_prefetch'] and b['window_requested_ub_bytes']==130592;source=pathlib.Path(b['build_dir']).parent;mf=json.loads((R/'source-delta-manifest.json').read_text())
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for f in (R/'n2').glob('*.flags.make'):assert all(d in f.read_text() for d in ['TILEXR_ABLATION_INPUT_BUFFERS=2','TILEXR_ABLATION_MXFP8_ONLY=1','TILEXR_ABLATION_INT8_ONLY=0','TILEXR_ABLATION_MXFP8_PREFETCH=1','TILEXR_ABLATION_SEND_SLOTS=8','TILEXR_ABLATION_INT8_VECTOR_SCALE=0'])
  focus=json.loads((R/'prefetch-static-focus.json').read_text());assert focus['sha']==s['sha'] and focus['window_begin']=='0xef8' and focus['first_quant_call']['pc']=='0x1074'
  assert focus['sender_events']==focus['baseline_sender_events'] and all(x['normalized_instruction_bodies_equal'] for x in focus['quant_function_comparison'])
  asm=R/'n2/kernel.disassembly.txt';assert sha(asm)==b['disassembly_sha256'];items=[];sym=''
  for line in asm.read_text().splitlines():
   m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
   if m:sym=m[2];continue
   m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
   if m and sym=='tilexr_ep_quant_mte_ablation$local':items.append((int(m[1],16),re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()))
  ins=dict(items);idx={pc:i for i,(pc,x) in enumerate(items)}
  for pc,text in [(0xee0,'BAR.ALL'),(0xee8,'WAIT_FLAG.MTE2.S'),(0xef4,'WAIT_FLAG.V.S'),(0xef8,'SYS_CNT'),(0xf04,'SET_FLAG.S.V'),(0xf08,'WAIT_FLAG_V.S'),(0xfb8,'MOV_OUT_TO_UB_ALIGN_V2.b8'),(0x1000,'MOV_OUT_TO_UB_ALIGN_V2.b16'),(0x1074,'VF')]:assert text in ins[pc]
  assert 'ADDI X17, X0, #1'==ins[0xf14] and 'ZEROEXT.u32 X1, X17'==ins[0xf1c]
  compare=ins[0xf20];assert compare=='CMP.GE.u64 X1, X4','Unknown last-token guard'
  assert ins[0xf24]=='JUMPCI #4032' and ins[0xfc0]=='MOV X17, X21' and ins[0xfc4]=='JUMPI #4128','Unknown last-token skip path'
  assert ins[0xf80]=='JUMPCI #4040' and ins[0xfbc]=='JUMPI #4100','Unknown on/off next-input branch'
  # Next >= N skips to fc0, restores current input state, and jumps1020 over both copies and ready publication.
  # Next < N falls through allocator; mode<2 branchesfc8 to b16@1000, else b8@fb8 then1004 ready publication.
  copy_branch=0xf28;last_branch=0x1020
  assert not any('MOV_OUT_TO_UB' in ins[pc] for pc in [0xf20,0xf24,0xfc0,0xfc4,0x1020])
  dequeue=[(pc,x) for pc,x in items if pc<0xef8 and x.startswith('GET_BUF_V ') and x.endswith(', #0')][-1];assert dequeue[0]<0xef8<0xf78
  assert ins[0xf78].startswith('GET_BUF.MTE2 ') and ins[0xf7c].startswith('RLS_BUF.MTE2 ') and ins[0x1014].startswith('GET_BUF.MTE2 ') and ins[0x101c].startswith('RLS_BUF.MTE2 ')
  tails=[hex(pc) for i,(pc,x) in enumerate(items) if pc>0x1074 and 'SYS_CNT' in x and any('SET_FLAG.MTE3.S' in z for q,z in items[max(0,i-5):i]) and any('WAIT_FLAG.MTE3.S' in z for q,z in items[max(0,i-2):i])];assert tails
  code=(source/'src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp').read_text();assert 'CopyMxfp8Input(queue, x, prequant, token + 1, mode);' in code and 'if (token + 1 < tokens)' in code
  review={'sha':s['sha'],'status':'PASS_FOR_TWO_WINDOW_PROCESSES','window_begin_SYS_CNT':'0xef8','first_extra_copy_pcs':['0xfb8 byte transfer','0x1000 BF16 quant input'],'first_quant_VF':'0x1074','queue_current_DeQue':hex(dequeue[0])+':'+dequeue[1],'next_input_queue_allocate':['0xf78 GET_BUF.MTE2 free','0xf7c RLS_BUF.MTE2 free'],'next_input_queue_ready':['0x1014 GET_BUF.MTE2 ready','0x101c RLS_BUF.MTE2 ready'],'next_token_guard':{'next_ADDI':'0xf14','zeroextend':'0xf1c','comparison':'0xf20:'+compare,'token0_next1_copy_branch':hex(copy_branch),'token127_next128_skip_branch':hex(last_branch),'last_skip_path':['0xf20 CMP.GE next,N','0xf24 taken to0xfc0','0xfc0 restore current','0xfc4 jump0x1020'],'quant_input_mode_path':'0xf80 taken->0xfc8->0x1000.b16','transfer_input_mode_path':'0xf80 fallthrough->0xfb8.b8->0x1004 ready'},'global_drains_then_counters':tails,'quant_function_bodies_equal_to_dbef':focus['quant_function_comparison'],'sender_event_counts_equal_to_dbef':True,'UB_bytes':130592,'ownership':'First copy0 enqueued; DeQue current before allocating/enqueuing next so depth1 not overfilled. Two slots retain normal queue GET/RLS. ON frees current after quant; OFF after pack. No extra input slot or output overwrite scheme.','limits':['Codegen shows Scalar submission ordering; no measured DMA execution intervals or exact overlap claim.','Queue GET/RLS may constrain issue; equal Set/Wait/Barrier counts do not mean zero stalls.','First extra input lies after primary counter in generated path. This is not proof of actual DMA start/completion timestamps.','Same UB layout and quant vector functions; baseline is separately measured dbef n2 and is not rerun.'],'correctness_scope':'Existing q/scales and transfer7680logical bytes checked; receives8192 but gap/padding not all byte-checked.'}
  (R/'assembly-review.json').write_text(json.dumps(review,indent=2));s['assembly_review_passed']=True;s['runs']=[];s['cases']=[];s['clock']={'cycles_per_second':1000000000,'frequency_source':'assumed_product_rule_1GHz'};s['correctness_scope']=review['correctness_scope'];save()
  smooth=G/'smooth.fp32';assert sha(smooth)=='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e';checker=G/'check_npu_status.py';assert sha(checker)=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
  def idle(name):
   p=subprocess.run(['/usr/bin/python3',str(checker),str(PAIR/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(R/(name+'.json')).write_text(p.stdout);s[name+'_exit']=p.returncode;save();assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle '+name
  for kind,flag in [('on','--window-quant-mxfp8'),('off','--window-transfer-mxfp8')]:
   name='prefetch-'+kind;work=R/name;work.mkdir();idle('pre-'+name);art=b['artifacts'];args=['timeout','--kill-after=10s','180s',art[0]['path'],art[1]['path'],str(smooth),'8','12',flag];s.update(status='RUNNING',stage=name,last_command=shlex.join(args),experiment_launched=True);save();start=time.monotonic()
   with (R/'logs'/(name+'.stdout')).open('wb') as out,(R/'logs'/(name+'.stderr')).open('wb') as err:p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'exec '+shlex.join(args)],cwd=work,stdout=out,stderr=err,timeout=210)
   stdout=(R/'logs'/(name+'.stdout')).read_text(errors='replace');stderr=(R/'logs'/(name+'.stderr')).read_text(errors='replace');run={'kind':kind,'stage':name,'exit':p.returncode,'wall_seconds':time.monotonic()-start,'command':shlex.join(args),'correctness_passed':False};s['runs'].append(run);save()
   if p.returncode:s['first_errors']=[x[:300] for x in (stderr+'\n'+stdout).splitlines() if re.search(r'error|failed|invalid|mismatch|exception',x,re.I)][:6];save()
   idle('post-'+name);assert p.returncode==0,'Process failed '+name
   assert 'input_buffers=2 mxfp8_only=1 mxfp8_prefetch=1 int8_only=0 int8_version=V0 send_slots=8' in stderr and 'assumed_product_rule_1GHz' in stderr
   label='mxfp8' if kind=='on' else 'mxfp8_matched_input_transfer';lines=[x for x in stdout.splitlines() if x.startswith(('mode,tokens,',label+','))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))));assert len(rows)==1 and rows[0]['mode']==label and int(rows[0]['tokens'])==128 and int(rows[0]['wire_bytes'])==1048576
   c={'kind':kind,'input_buffers':2,'prefetch':True,**{k:(v if k=='mode' else float(v)) for k,v in rows[0].items()}};assert c['window_cycles_min']>0 and abs(c['window_assumed_us_median']-c['window_cycles_median']/1000)<1e-8
   (work/'raw-host-output.csv').write_text('\n'.join(lines)+'\n');s['cases'].append(c);run['correctness_passed']=True;save()
  assert len(s['runs'])==len(s['cases'])==2 and all(x['correctness_passed'] for x in s['runs']);changes=[]
  for x in s['cases']:
   old=next(y for y in s['baseline_reference']['cases'] if y['kind']==x['kind']);d=x['window_assumed_us_median']-old['window_assumed_us_median'];changes.append({'kind':x['kind'],'baseline_sha':s['baseline_reference']['sha'],'new_sha':s['sha'],'baseline_window_us':old['window_assumed_us_median'],'prefetch_window_us':x['window_assumed_us_median'],'new_minus_old_us':d,'new_over_old_minus_one_percent':100*(x['window_assumed_us_median']/old['window_assumed_us_median']-1),'baseline_acl_us':old['acl_total_init_included_us_median'],'prefetch_acl_us':x['acl_total_init_included_us_median'],'acl_new_minus_old_us':x['acl_total_init_included_us_median']-old['acl_total_init_included_us_median']})
  a=next(x for x in s['cases'] if x['kind']=='on');z=next(x for x in s['cases'] if x['kind']=='off');oldon=next(x for x in s['baseline_reference']['cases'] if x['kind']=='on');oldoff=next(x for x in s['baseline_reference']['cases'] if x['kind']=='off');s['on_off']={'prefetch_delta_us':a['window_assumed_us_median']-z['window_assumed_us_median'],'prefetch_delta_per_token_us':(a['window_assumed_us_median']-z['window_assumed_us_median'])/128,'baseline_delta_us':oldon['window_assumed_us_median']-oldoff['window_assumed_us_median']};s['changes']=changes
  for name,rows in [('cases.csv',s['cases']),('comparison.csv',changes),('on-off.csv',[s['on_off']])]:
   with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
  for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for x in s['baseline_reference']['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  s['limitations']=['Only2new Window processes, each128/5warm20samples. Olddbef n2 is an independent earlier reference, not remeasured/paired.','Window SYS_CNT1GHz assumed; raw-cycle aggregates retained, no per-sample raw timestamps. ACL full kernel secondary.','Generated submission order and unchanged quant VFs do not measure actual MTE2/Vector/MTE3 overlap or exact hiding.','On/off both input14336B and output8192B; prep/free dependencies differ; no causal purequant claim.','q/scales +transfer7680logical bytes checked; received full8192 but gap/padding not all checked.'];s.update(status='PASS',experiment_exit=0);save()
 except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:400]);save()
 columns=['kind','window_cycles_median','window_cycles_min','window_cycles_max','window_assumed_us_median','window_assumed_us_min','window_assumed_us_max','acl_total_init_included_us_median','acl_total_init_included_us_min','acl_total_init_included_us_max'];brief={k:s.get(k) for k in ['sha','status','stage','assembly_review_passed','changes','on_off','error','first_errors']};brief.update(case_columns=columns,cases=[[x[k] for k in columns] for x in s.get('cases',[])],process_count=len(s.get('runs',[])),root=str(R),no_compile=True,hccl_repeated=False,trace_run=False);text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3500;print(text)
 if s['status']=='STOPPED':print(json.dumps({'stage':s.get('stage'),'error':s.get('error'),'first_errors':s.get('first_errors',[])}),file=sys.stderr);raise SystemExit(1)
if __name__=='__main__':main()
