"""Resume verified a96 builds: two numerical checks then exactly four measurement processes, no compile/trace/HCCL replay."""
import pathlib,json,hashlib,subprocess,shlex,re,csv,io,collections,time,sys,shutil
R=pathlib.Path('/root/tilexr-build-validation/int8-input-buffer-a96c87288b36-v1')
G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
PAIR=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 s=json.loads((R/'result.json').read_text());assert s['sha']=='a96c87288b36e4c393dca5cb61296f8ebbaf231f' and s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW' and not s['experiment_launched'],'Inspect existing receipt; never replay experiments'
 shutil.copy2(R/'result.json',R/'build-result.before-measure.json')
 def save():(R/'result.json').write_text(json.dumps(s,indent=2))
 native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\n'
 try:
  assert s['flags_only_input_count_differs'] and len(s['builds'])==2
  mf=json.loads((R/'source-delta-manifest.json').read_text());source=pathlib.Path(s['builds'][0]['build_dir']).parent
  for x in mf['files']:assert sha(source/x['path'])==x['sha256'],'Source identity changed'
  review_document=json.loads((R/'assembly-review.json').read_text());assert review_document['sha']==s['sha'] and review_document['status']=='PASS_FOR_NUMERICAL_CHECKS'
  assert all(x['status']=='DEPENDENCIES_CLOSED_WITH_INFERRED_CFG' for x in review_document['variants'])
  boundaries=[]
  for b in s['builds']:
   n=b['input_buffers'];assert b['int8_only'] and not b['mxfp8_only'] and b['send_slots']==8 and b['int8_version']=='V0'
   for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256'],'Artifact identity changed'
   for f in (R/('n'+str(n))).glob('*.flags.make'):
    assert all(x in f.read_text() for x in ['TILEXR_ABLATION_INPUT_BUFFERS='+str(n),'TILEXR_ABLATION_INT8_ONLY=1','TILEXR_ABLATION_MXFP8_ONLY=0','TILEXR_ABLATION_MXFP8_PREFETCH=0','TILEXR_ABLATION_SEND_SLOTS=8','TILEXR_ABLATION_INT8_VECTOR_SCALE=0'])
   p=R/('n'+str(n))/'kernel.disassembly.txt';assert sha(p)==b['disassembly_sha256'];sender=[];symbol=''
   for line in p.read_text().splitlines():
    m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
    if m:symbol=m[2];continue
    m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
    if m and symbol=='tilexr_ep_quant_mte_ablation$local':sender.append((int(m[1],16),m[2].strip()))
   begin=next(i for i,(pc,ins) in enumerate(sender) if 'SYS_CNT' in ins)
   assert all(any(text in ins for pc,ins in sender[max(0,begin-9):begin]) for text in ['BAR.ALL','WAIT_FLAG.MTE2.S','WAIT_FLAG.V.S'])
   assert any('SET_FLAG.S.V' in ins for pc,ins in sender[begin+1:begin+7])
   ends=[hex(pc) for i,(pc,ins) in enumerate(sender) if 'SYS_CNT' in ins and any('SET_FLAG.MTE3.S' in text for q,text in sender[max(0,i-5):i]) and any('WAIT_FLAG.MTE3.S' in text for q,text in sender[max(0,i-2):i])];assert ends
   boundaries.append({'input_buffers':n,'window_begin_SYS_CNT':hex(sender[begin][0]),'generated_global_drain_then_counter_sites':ends})
  (R/'window-boundaries.json').write_text(json.dumps(boundaries,indent=2));s['assembly_review_passed']=True;s['correctness_scope']=review_document['correctness_scope'];s['runs']=[];s['checks']=[];s['cases']=[];s['clock']={'cycles_per_second':1000000000,'frequency_source':'assumed_product_rule_1GHz'};save()
  smooth=G/'smooth.fp32';assert sha(smooth)=='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e'
  checker=G/'check_npu_status.py';assert sha(checker)=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
  def idle(name):
   p=subprocess.run(['/usr/bin/python3',str(checker),str(PAIR/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(R/(name+'.json')).write_text(p.stdout);s[name+'_exit']=p.returncode;save();assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle '+name
  for n,kind,flag in [(1,'check','--check-int8'),(2,'check','--check-int8'),(1,'on','--window-quant-int8'),(1,'off','--window-transfer-int8'),(2,'off','--window-transfer-int8'),(2,'on','--window-quant-int8')]:
   b=next(x for x in s['builds'] if x['input_buffers']==n);art=b['artifacts'];name='n'+str(n)+'-'+kind;work=R/name;work.mkdir();idle('pre-'+name)
   args=['timeout','--kill-after=10s','180s',art[0]['path'],art[1]['path'],str(smooth),'8','12',flag];s.update(status='RUNNING',stage=name,last_command=shlex.join(args),experiment_launched=True);save();start=time.monotonic()
   with (R/'logs'/(name+'.stdout')).open('wb') as out,(R/'logs'/(name+'.stderr')).open('wb') as err:p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'exec '+shlex.join(args)],cwd=work,stdout=out,stderr=err,timeout=210)
   out=(R/'logs'/(name+'.stdout')).read_text(errors='replace');err=(R/'logs'/(name+'.stderr')).read_text(errors='replace');run={'input_buffers':n,'kind':kind,'stage':name,'exit':p.returncode,'wall_seconds':time.monotonic()-start,'command':shlex.join(args),'correctness_passed':False};s['runs'].append(run);save()
   if p.returncode:s['first_errors']=[x[:300] for x in (err+'\n'+out).splitlines() if re.search(r'error|failed|invalid|mismatch|exception',x,re.I)][:6];save()
   idle('post-'+name);assert p.returncode==0,'Process failed '+name
   assert 'input_buffers='+str(n)+' mxfp8_only=0 mxfp8_prefetch=0 int8_only=1 int8_version=V0 send_slots=8' in err
   if kind=='check':
    assert 'INT8_NUMERICS_PASS version=V0 tokens=16' in out;run['correctness_passed']=True;s['checks'].append({'input_buffers':n,'tokens':16,'exit':0,'correctness_passed':True});save();continue
   assert len(s['checks'])==2 and 'assumed_product_rule_1GHz' in err
   label='int8' if kind=='on' else 'int8_matched_input_transfer';lines=[x for x in out.splitlines() if x.startswith(('mode,tokens,',label+','))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))));assert len(rows)==1 and rows[0]['mode']==label and int(rows[0]['tokens'])==128 and int(rows[0]['wire_bytes'])==128*8192
   c={'input_buffers':n,'kind':kind,**{k:(v if k=='mode' else float(v)) for k,v in rows[0].items()}};assert c['window_cycles_min']>0 and abs(c['window_assumed_us_median']-c['window_cycles_median']/1000)<1e-8
   (work/'raw-host-output.csv').write_text('\n'.join(lines)+'\n');s['cases'].append(c);run['correctness_passed']=True;save()
  assert len(s['runs'])==6 and len(s['checks'])==2 and len(s['cases'])==4 and all(x['correctness_passed'] for x in s['runs'])
  ds=[]
  for n in [1,2]:
   a=next(x for x in s['cases'] if x['input_buffers']==n and x['kind']=='on');b=next(x for x in s['cases'] if x['input_buffers']==n and x['kind']=='off');d=a['window_assumed_us_median']-b['window_assumed_us_median'];ds.append({'input_buffers':n,'on_window_us':a['window_assumed_us_median'],'off_window_us':b['window_assumed_us_median'],'on_minus_off_us':d,'delta_per_token_us':d/128,'on_acl_us':a['acl_total_init_included_us_median'],'off_acl_us':b['acl_total_init_included_us_median'],'acl_on_minus_off_us':a['acl_total_init_included_us_median']-b['acl_total_init_included_us_median']})
  changes=[]
  for kind in ['on','off']:
   a=next(x for x in s['cases'] if x['input_buffers']==1 and x['kind']==kind);b=next(x for x in s['cases'] if x['input_buffers']==2 and x['kind']==kind)
   changes.append({'kind':kind,'n1_window_us':a['window_assumed_us_median'],'n2_window_us':b['window_assumed_us_median'],'n2_minus_n1_us':b['window_assumed_us_median']-a['window_assumed_us_median'],'n2_over_n1_minus_one_percent':100*(b['window_assumed_us_median']/a['window_assumed_us_median']-1),'n2_minus_n1_acl_us':b['acl_total_init_included_us_median']-a['acl_total_init_included_us_median']})
  s['deltas']=ds;s['changes']=changes;s['delta_change_us']=ds[1]['on_minus_off_us']-ds[0]['on_minus_off_us'];s['delta_change_per_token_us']=s['delta_change_us']/128
  for name,rows in [('cases.csv',s['cases']),('comparison.csv',ds),('n2-vs-n1.csv',changes)]:
   with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
  for b in s['builds']:
   for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  s['limitations']=['Only this a96 INT8-only n1/n2 are compared; both reuse currently owned input for half. Old2e45 compiled-only/noNPU; oldallmode not a baseline.','No explicit software prefetch. Input buffer count changes UB addresses and queue administration.','Each case one process,5warmup20samples,N128; aggregates only, no per-sample timestamps.','Window begins after first input ready; later input included, ends after finalMTE3_S. ACL full kernel secondary.','SYS_CNT1GHz assumed, not calibrated; no exact hiding ratio.','INT8 on/off both read28672B Smooth and14336B input; register JUMP CFG decode remains inferred, not official ISA.','Receives8192B but only q/scales and transfer7680 logical bytes checked; wire gaps/padding not all checked.'];s.update(status='PASS',experiment_exit=0);save()
 except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:400]);save()
 brief={k:s.get(k) for k in ['sha','status','stage','assembly_review_passed','checks','cases','deltas','changes','delta_change_us','delta_change_per_token_us','error','first_errors']};brief.update(root=str(R),process_count=len(s.get('runs',[])),compiled=False,hccl_repeated=False,trace_run=False);columns=['input_buffers','kind','window_cycles_median','window_cycles_min','window_cycles_max','window_assumed_us_median','window_assumed_us_min','window_assumed_us_max','acl_total_init_included_us_median','acl_total_init_included_us_min','acl_total_init_included_us_max'];brief['case_columns']=columns;brief['cases']=[[x[k] for k in columns] for x in s.get('cases',[])];text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3500;print(text)
 if s['status']=='STOPPED':print(json.dumps({'stage':s.get('stage'),'error':s.get('error'),'first_errors':s.get('first_errors',[])}),file=sys.stderr);raise SystemExit(1)
if __name__=='__main__':main()
