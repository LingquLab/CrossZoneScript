# Copyright (c) 2026 TileXR Project.
# 按显式case列表串行运行独立对照程序，核验所有rank退出、逐轮校验和同口径批计时。
from pathlib import Path
from connection import *
ns={"cloud":lambda i,cmd,**kw:cloud(i,cmd,kw.get("input"),kw.get("timeout",120))}
import argparse,json,shlex,re,statistics,concurrent.futures,sys,math
a=argparse.ArgumentParser();a.add_argument('--args-file',type=Path,required=True);args=json.loads(a.parse_args().args_file.read_text())
base=base;evidence=root/'g64-evidence/cases';evidence.mkdir(parents=True,exist_ok=True)
mpi=(root/'g64-evidence/mpi-command.txt').read_text()
qualification=json.loads((root/'g64-evidence/qualification.json').read_text())
assert qualification['exit_code']==0
assert len(qualification['rows'])==64
assert any('1073741824' in line and 'success' in line for row in qualification['rows'] if row['rank']==0 for line in row['tail'])
def call(i,cmd,timeout=120,label='query'):
 p=ns['cloud'](i,'set -e; '+cmd,capture_output=True,timeout=timeout)
 (evidence/(label+'-node'+str(i)+'.out')).write_bytes(p.stdout);(evidence/(label+'-node'+str(i)+'.err')).write_bytes(p.stderr);return p
def collect(i,outdir,label):
 code=r'''from pathlib import Path
import json
d=Path(DIR)
print(json.dumps([{'name':p.name,'text':p.read_text(errors='replace')} for p in sorted(d.glob('rank*.log'))]))'''.replace('DIR',repr(outdir))
 p=call(i,'python3 -c '+shlex.quote(code),label=label+'-collect')
 assert p.returncode==0
 rows=json.loads(p.stdout.decode(errors='replace').splitlines()[-1])
 d=evidence/label;d.mkdir(exist_ok=True)
 for row in rows:(d/row['name']).write_text(row['text'])
 return rows
results=[]
for case in args['cases']:
 label=case['label'];assert re.fullmatch('[a-zA-Z0-9_.-]+',label)
 version=case.get('version','candidate');assert version in ['c192','interleave64','checked64','firstgap64','permutation64']
 profile=case.get('profile',False);build=base+'/'+version+('/on' if profile else '/off')
 mode=case['mode'];assert mode in ['check','perf','profile']
 backend=case.get('backend','tilexr');assert backend in ['hccl','tilexr']
 outdir=base+'/results/'+label
 for i in range(8):
  prep='test ! -e '+outdir+'; mkdir -p '+outdir
  if case.get('resume_empty',False):prep='if test -d '+outdir+' && test -z "$(ls -A '+outdir+')"; then :; else '+prep+'; fi'
  for attempt in range(3):
   p=call(i,prep,label=label+'-prepare-attempt'+str(attempt))
   if p.returncode==0:break
   if p.returncode!=255:break
  assert p.returncode==0,'existing nonempty case output or preparation failure'
 env={'HCCL_SOCKET_IFNAME':'eth0','HCCL_OP_EXPANSION_MODE':'AI_CPU','HCCL_CONNECT_TIMEOUT':'120','HCCL_EXEC_TIMEOUT':'120','HCCL_WHITELIST_DISABLE':'1','TILEXR_COMM_ID':'12.16.6.101:29600','TILEXR_ENABLE_CREDIT_IPC':'1','TILEXR_ENABLE_SDMA':'1','TILEXR_UDMA_SHARED_QP_COUNT':'39','TILEXR_A5_NO_CREDIT':str(case.get('no_credit',1))}
 if version in ['checked64','firstgap64','permutation64']:env['VERIFY_REQUIRE_CHECK']='1'
 env['TILEXR_A5_INTERLEAVE']=str(case.get('interleave',0))
 if backend=='hccl':
  env={k:v for k,v in env.items() if not k.startswith('TILEXR_') and k!='HCCL_EXEC_TIMEOUT'}
 for key,name in [('overlap_copy','TILEXR_A5_OVERLAP_COPY'),('interleave','TILEXR_A5_INTERLEAVE'),('primary_1024','TILEXR_A5_PRIMARY_1024'),('magic_skip','VERIFY_MAGIC_SKIP'),('gap_us','VERIFY_CLOCK_GAP_US'),('period_us','VERIFY_CLOCK_PERIOD_US'),('first_gap_us','VERIFY_CLOCK_FIRST_GAP_US'),('relative','VERIFY_CLOCK_RELATIVE')]:
  if key in case:env[name]=str(case[key])
 if case.get('gap_us'):env['VERIFY_CLOCK_DIR']=outdir+'/clock'
 if profile:
  import uuid
  sys.path.insert(0,str(root/'g64-evidence/sdk/tools/profiling/python'))
  from tilexr_profiling.manifest import mapping_fingerprint
  from tilexr_profiling.collectives import build_collective_expected,collective_capture_id
  mapping=root/'g64-evidence/sdk/src/collectives/kernels/tilexr_alltoall_a5.mapping.json'
  seed=str(uuid.uuid4());env.update(TILEXR_PROFILING_OUTPUT_DIR=outdir+'/profile',TILEXR_PROFILING_CAPTURE_ID=seed,TILEXR_PROFILING_A5_MAPPING_SHA256=mapping_fingerprint(mapping))
  planned=evidence/(label+'-expected');planned.mkdir()
  for ordinal in range(4):
   expected=build_collective_expected(mapping,collective_capture_id(seed,ordinal),64,48)
   (planned/(str(ordinal)+'.json')).write_text(json.dumps(expected))
 exported=' '.join('-x '+shlex.quote(k+'='+v) for k,v in env.items())
 rounds=int(case.get('rounds',8));window=int(case.get('window',2))
 binary=build+('/alltoall_verify' if version in ['checked64','firstgap64','permutation64'] else '/alltoall_verify-v2')
 command='timeout --signal=TERM --kill-after=15 '+str(case.get('timeout',600))+' '+mpi+' '+exported+' '+base+'/rank_runner.sh '+outdir+' '+build+'/install/lib '+binary+' '+backend+' '+mode+' '+str(case.get('bytes',1073741824))+' '+str(rounds)+' '+str(window)+' '+str(case.get('delay_rank',-1))+' '+str(case.get('delay_ms',20))
 (evidence/(label+'-command.txt')).write_text(command)
 p=call(0,command,timeout=case.get('timeout',600)+30,label=label+'-run')
 rows=[]
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
  for subset in pool.map(lambda i:collect(i,outdir,label),range(8)):rows+=subset
 text='\n'.join(row['text'] for row in rows)
 failures=[line[:400] for line in text.splitlines() if re.search(r'FAIL |MISMATCH|failed|cleanup incomplete|unimport failed|invalid pointer|double.free|timed? ?out',line,re.I)]
 passes=re.findall(r'PASS rank=(\d+) backend='+backend+' mode='+mode,text)
 terminal=re.findall(r'RUNNER_EXIT rank=(\d+) code=(\d+)',text)
 result={'case':case,'returncode':p.returncode,'pass_ranks':sorted(map(int,passes)),'terminal':terminal,'failure_excerpt':failures[:8],'output_directory':outdir,'green_logs':str(evidence/label)}
 valid=p.returncode==0 and len(passes)==64 and set(map(int,passes))==set(range(64)) and len(terminal)==64 and all(code=='0' for r,code in terminal)
 if mode=='check':
  checks=re.findall(r'CHECK rank=(\d+) iteration=(\d+) bytes=(\d+) errors=0',text)
  pairs=[(int(r),int(i)) for r,i,b in checks]
  valid=valid and len(pairs)==64*rounds and set(pairs)=={(r,i) for r in range(64) for i in range(rounds)}
  result['validated_rounds_per_rank']=rounds if valid else 0
 else:
  samples=re.findall(r'SAMPLE rank=(\d+) backend='+backend+r' batch=(\d+) event_us=([\d.e+\-]+) wall_us=([\d.e+\-]+)',text)
  count=1 if mode=='profile' else 7
  valid=valid and len(samples)==64*count and {(int(r),int(b)) for r,b,e,w in samples}=={(r,b) for r in range(64) for b in range(count)}
  if len(samples)==64*count:
   event=[max(float(e) for r,b,e,w in samples if int(b)==i) for i in range(count)]
   wall=[max(float(w) for r,b,e,w in samples if int(b)==i) for i in range(count)]
   valid=valid and all(math.isfinite(x) and x>0 for x in event+wall)
   result.update(max_rank_event_us=event,max_rank_wall_us=wall)
   if mode=='perf':result.update(steady_event_us=statistics.median(event[-4:]),steady_wall_us=statistics.median(wall[-4:]))
 result['status']='PASS' if valid and not failures else 'FAIL'
 results.append(result);(evidence/(label+'-summary.json')).write_text(json.dumps(result,indent=2))
 compact={k:v for k,v in result.items() if k not in ['terminal','pass_ranks']};compact['pass_rank_count']=len(passes);print(json.dumps(compact),flush=True)
 if result['status']!='PASS':
  print('CASE_FAILED '+label+' '+json.dumps(result['failure_excerpt']),file=sys.stderr)
  raise SystemExit(2)
(evidence/('batch-'+args.get('name','cases')+'.json')).write_text(json.dumps(results,indent=2))
