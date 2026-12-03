"""Collect one bounded profile of the validated ad30 experiment, with no source changes."""
import json,pathlib,runpy,subprocess
REMOTE=r'''
import pathlib,json,subprocess,hashlib,shlex,time,csv,io,re,os
BASE=pathlib.Path('/root/tilexr-build-validation/quant-mte-ad30f3c4f90b-native-peer-v1')
ROOT=BASE/'profile-pipe-once-v1'
GATES=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
ROOT.mkdir(exist_ok=False)
r=json.loads((BASE/'result.json').read_text()); assert r['status']=='PASS'
s={'sha':r['sha'],'host':'90.90.93.81','devices':[0,4],'cann_version':'9.3.0','root':str(ROOT),'status':'PREPARING','profile_launched':False,'hccl_repeated':False}
def save(): (ROOT/'result.json').write_text(json.dumps(s,indent=2))
prefix='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES\n'
try:
 for item in r['artifacts']+[r['resolved_tile_comm']]:
  assert hashlib.sha256(pathlib.Path(item['path']).read_bytes()).hexdigest()==item['sha256']
 s['artifacts']=r['artifacts'];s['resolved_tile_comm']=r['resolved_tile_comm']
 binary=r['artifacts'][0]['path']; kernel=r['artifacts'][1]['path']; smooth=GATES/'smooth.fp32'
 assert hashlib.sha256(smooth.read_bytes()).hexdigest()==r['smooth_metadata']['sha256']
 s['smooth_metadata']=r['smooth_metadata']
 q=json.loads(pathlib.Path(r['reused_hccl_qualification']).read_text()); assert q['qualification_verified'] and q['devices']==[0,4]
 s['reused_hccl_qualification']=r['reused_hccl_qualification']
 tool=pathlib.Path('/usr/local/Ascend/cann-9.3.0/bin/msprof')
 s['msprof']={'path':str(tool),'resolved_path':str(tool.resolve()),'sha256':hashlib.sha256(tool.read_bytes()).hexdigest(),'version_flag_supported':False}
 versions=[]
 for f in [pathlib.Path('/usr/local/Ascend/cann-9.3.0/version.info'),pathlib.Path('/usr/local/Ascend/cann-9.3.0/tools/profiler/version.info'),pathlib.Path('/usr/local/Ascend/cann-9.3.0/tools/profiler/version.txt'),tool.resolve().parent/'version.info']:
  if f.is_file():versions.append({'file':str(f),'text':f.read_text(errors='replace')[:900]})
 s['version_metadata']=versions
 checker=GATES/'check_npu_status.py';assert hashlib.sha256(checker.read_bytes()).hexdigest()=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
 config=ROOT/'env_list.json';config.write_text(json.dumps({'version':1,'defaults':{'devices':[0,4],'probe_timeout_seconds':15},'environments':[{'name':'host81-profile','ssh':'local'}]}))
 p=subprocess.run(['/usr/bin/python3',str(checker),str(config),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
 (ROOT/'pre-occupancy.json').write_text(p.stdout);s['pre_occupancy_exit']=p.returncode
 assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Devices not confirmed idle; profile not launched'
 args=['timeout','--kill-after=10s','300s',str(tool),'--output='+str(ROOT/'profile'),'--aic-mode=task-based','--aic-metrics=PipeUtilization','--task-time=on','--runtime-api=on','--type=all',binary,kernel,str(smooth),'0','4']
 s.update(status='PROFILING',profile_launched=True,command=shlex.join(args));save()
 start=time.monotonic()
 with (ROOT/'stdout.log').open('wb') as out,(ROOT/'stderr.log').open('wb') as err:
  p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'exec '+shlex.join(args)],cwd=ROOT,stdout=out,stderr=err,timeout=330)
 s['wall_seconds_including_export']=time.monotonic()-start;s['profiler_exit']=p.returncode
 out=(ROOT/'stdout.log').read_text(errors='replace');err=(ROOT/'stderr.log').read_text(errors='replace')
 lines=[x for x in out.splitlines() if x.startswith(('mode,tokens,','mxfp8,','int8,'))]
 rows=list(csv.DictReader(io.StringIO('\n'.join(lines)))); expected={(m,n) for m in ['mxfp8','int8'] for n in [16,32,64,128]}
 passed=p.returncode==0 and len(rows)==8 and {(x['mode'],int(x['tokens'])) for x in rows}==expected
 s.update(profiled_correctness_passed=passed,csv=lines,status='PROFILE_COMPLETE' if passed else 'PROFILE_FAILED')
 old=list(csv.DictReader(io.StringIO('\n'.join(r['csv']))));old={(x['mode'],x['tokens']):float(x['median_us']) for x in old}
 s['event_median_overhead']=[{'mode':x['mode'],'tokens':int(x['tokens']),'profile_median_us':float(x['median_us']),'prior_baseline_median_us':old[x['mode'],x['tokens']],'ratio':float(x['median_us'])/old[x['mode'],x['tokens']]} for x in rows]
 if not passed:s['first_errors']=[x[:450] for x in (err+'\n'+out).splitlines() if re.search(r'error|fail|mismatch|exception|timeout',x,re.I)][:6]
 s['export_files']=[];s['csv_schemas']=[]
 for f in sorted((ROOT/'profile').rglob('*')):
  if not f.is_file() or f.suffix.lower() not in ['.csv','.json','.db']:continue
  if len(s['export_files'])<45:s['export_files'].append({'path':str(f.relative_to(ROOT)),'bytes':f.stat().st_size})
  if f.suffix=='.csv' and len(s['csv_schemas'])<12:
   with f.open(errors='replace',newline='') as h:
    reader=csv.DictReader(h);header=reader.fieldnames;first=next(reader,None)
   s['csv_schemas'].append({'file':str(f.relative_to(ROOT)),'columns':header,'first_row':first})
 p=subprocess.run(['/usr/bin/python3',str(checker),str(config)],capture_output=True,text=True,timeout=45)
 (ROOT/'post-occupancy.json').write_text(p.stdout);s['post_occupancy_exit']=p.returncode
except Exception as e:s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:350])
save()
brief={k:v for k,v in s.items() if k not in ['csv_schemas','smooth_metadata']}
brief['csv_schemas']=[{'file':x['file'],'columns':x['columns']} for x in s.get('csv_schemas',[])][:8]
brief['export_files']=s.get('export_files',[])[:22]
print(json.dumps(brief))
'''
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=560)
 pathlib.Path('ad30-profile-pipe-once.transport.log').write_text(p.stdout+p.stderr)
 assert p.returncode==0,'Interrupted; inspect profile-pipe-once-v1/result.json before recovery'
 print(json.dumps(json.loads(p.stdout)))
if __name__=='__main__':main()
