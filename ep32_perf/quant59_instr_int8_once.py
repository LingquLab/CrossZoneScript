import pathlib,runpy,subprocess,json
REMOTE=r'''
import pathlib,json,subprocess,hashlib,shlex,csv,io,re,time,collections
P=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
R=P/'instr-int8-v1';R.mkdir(exist_ok=False)
s={'sha':'59ed61ed374a54e5c1921d191be8ad6e925ec18c','devices':[8,12],'mode':'int8','tokens':128,'status':'PREPARING','collection_launched':False,'root':str(R)}
def save():(R/'result.json').write_text(json.dumps(s,indent=2))
try:
 old=json.loads((P/'result.json').read_text());assert old['hccl_qualification']['exit']==0 and old['hccl_qualification']['devices']==[8,12]
 for a in old['artifacts']+[old['resolved_tile_comm']]:assert hashlib.sha256(pathlib.Path(a['path']).read_bytes()).hexdigest()==a['sha256']
 s['artifacts']=old['artifacts'];s['resolved_tile_comm']=old['resolved_tile_comm'];s['hccl_reused']=str(P/'result.json')
 G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1');smooth=G/'smooth.fp32'
 assert hashlib.sha256(smooth.read_bytes()).hexdigest()==old['smooth_metadata']['sha256']
 checker=G/'check_npu_status.py'
 p=subprocess.run(['/usr/bin/python3',str(checker),str(P/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
 (R/'pre-occupancy.json').write_text(p.stdout);s['pre_occupancy_exit']=p.returncode
 assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle'
 binary=old['artifacts'][0]['path'];kernel=old['artifacts'][1]['path'];tool='/usr/local/Ascend/cann-9.3.0/tools/msopprof/bin/msopprof'
 args=['timeout','--kill-after=10s','360s',tool,'--aic-metrics=InstrTimeline','--instr-timeline-pipe=vector|mte2|mte3','--kernel-name=tilexr_ep_quant_mte_ablation','--launch-count=1','--launch-skip-before-match=5','--warm-up=0','--replay-mode=application','--output='+str(R/'raw'),binary,kernel,str(smooth),'8','12','--profile-int8']
 s.update(status='COLLECTING',collection_launched=True,command=shlex.join(args));save()
 prefix='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES\n'
 with (R/'stdout.log').open('wb') as out,(R/'stderr.log').open('wb') as err:
  p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'exec '+shlex.join(args)],cwd=R,stdout=out,stderr=err,timeout=390)
 s['exit']=p.returncode
 out=(R/'stdout.log').read_text(errors='replace');err=(R/'stderr.log').read_text(errors='replace')
 lines=['mode,tokens,wire_bytes,median_us,min_us,max_us']+[x for x in out.splitlines() if x.startswith('int8,')]
 rows=list(csv.DictReader(io.StringIO('\n'.join(lines))))
 s['application_csv']=lines;s['correctness_passed']=p.returncode==0 and len(rows)>0 and all(x['tokens']=='128' for x in rows) and not re.search(r'mismatch|failed:|runtime error',out+'\n'+err,re.I)
 s['log_tail']=(err+'\n'+out).splitlines()[-12:]
 s['first_errors']=[x[:400] for x in (err+'\n'+out).splitlines() if re.search(r'error|unsupported|invalid|fail',x,re.I)][:5]
 s['files']=[];s['json_schemas']=[];s['csv_schemas']=[]
 for f in sorted((R/'raw').rglob('*')):
  if not f.is_file():continue
  if len(s['files'])<60:s['files'].append({'file':str(f.relative_to(R)),'bytes':f.stat().st_size})
  if f.suffix=='.json' and f.stat().st_size<80000000 and len(s['json_schemas'])<8:
   try:
    obj=json.loads(f.read_text());ev=obj.get('traceEvents',[]) if isinstance(obj,dict) else obj
    x={'file':str(f.relative_to(R)),'type':type(obj).__name__}
    if isinstance(obj,dict):x['keys']=list(obj)[:12]
    if isinstance(ev,list):
     x['count']=len(ev);x['examples']=ev[:2]
     x['event_keys']=sorted({k for e in ev[:200] if isinstance(e,dict) for k in e})
     x['argument_keys']=sorted({k for e in ev[:500] if isinstance(e,dict) and isinstance(e.get('args'),dict) for k in e['args']})
     x['sample_instruction_events']=[e for e in ev if isinstance(e,dict) and re.search(r'pc|addr|instr|MOV_|VF|CAST',str(e),re.I)][:3]
    s['json_schemas'].append(x)
   except (ValueError,UnicodeError):pass
  if f.suffix=='.csv' and len(s['csv_schemas'])<6:
   with f.open(newline='',errors='replace') as h:
    reader=csv.DictReader(h);s['csv_schemas'].append({'file':str(f.relative_to(R)),'columns':reader.fieldnames,'first':next(reader,None)})
 p=subprocess.run(['/usr/bin/python3',str(checker),str(P/'env_list.json')],capture_output=True,text=True,timeout=45)
 (R/'post-occupancy.json').write_text(p.stdout);s['post_occupancy_exit']=p.returncode
 s['status']='COLLECTED_NEEDS_INSTRUCTION_ANALYSIS' if s['correctness_passed'] else 'COLLECTION_FAILED'
except Exception as e:s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:450])
save();print(json.dumps(s))
'''
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=620)
 pathlib.Path('quant59-instr-int8-once.transport.log').write_text(p.stdout+p.stderr)
 assert p.returncode==0,'Inspect instr-int8-v1/result.json before any retry: '+p.stderr[-250:]
 print(json.dumps(json.loads(p.stdout)))
if __name__=='__main__':main()
