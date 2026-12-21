"""Reconstruct failed boundary from recorded successful sync count, offline only."""
from settings import load_request,evidence_dir
import json,re,hashlib
from pathlib import Path
args,config=load_request();e=evidence_dir(config);label='segments-r784-k20-r02'
root=e/'cases'/label
rank0=(root/'rank0.log').read_text();command=(e/'cases'/(label+'-command.txt')).read_text()
case_config=json.loads((e/'cases'/(label+'-config.json')).read_text())
assert 'VERIFY_MAGIC_SKIP' not in command and 'VERIFY_MAGIC_SKIP' not in case_config['env']
train=re.findall(r'^CLOCK_TRAIN round=(\d+) precision_ns=(\d+) all_ready=(\d+)$',rank0,re.M)
assert train and [int(t[0]) for t in train]==list(range(len(train)))
assert train[-1][2]=='1'
assert len(re.findall(r'^CLOCK_MODEL rank=0 ',rank0,re.M))==1
assert len(re.findall(r'^INITIAL_PACING rank=0 ',rank0,re.M))==1
n_sync=len(train)
source=(Path(__file__).parent/'alltoall_segments.cpp').read_text()
assert 'for(int i=0;i<30;++i) launch(send[0],recv[0]);' in source
assert 'validate(0,0); fill(0,1000000); launch(send[0],recv[0]);' in source
assert source.count('if(pacing.enabled) { auto initial0=')==1
rows=[]
for log in root.glob('rank*.log'):
 rank=int(re.fullmatch(r'rank(\d+)\.log',log.name).group(1))
 for line in log.read_text().splitlines():
  if 'A5 Grouped error' not in line:continue
  fields=dict(re.findall(r'(\w+)=([^ ]+)',line));magic=int(fields['magic']);iteration=magic-32-n_sync
  tokens={}
  for key in ['primary','secondary']:
   value=int(fields[key]);tokens[key]=dict(raw=value,magic=value>>16,group=((value&65535)-1)//4 if value else None,low16=value&65535,formal_iteration=(value>>16)-32-n_sync if value else None)
  rows.append(dict(rank=rank,core=int(fields['core']),code=int(fields['code']),group=int(fields['group']),peer=int(fields['peer']),detail=int(fields['detail']),magic=magic,formal_iteration=iteration,tokens=tokens))
minimum=min(row['formal_iteration'] for row in rows)
result=dict(label=label,successful_clock_synchronize_count=n_sync,clock_train_rounds=[int(t[0]) for t in train],calibration_generation_count=1,verify_magic_skip=False,launch_sequence=dict(initial_magic=1,free_warmup=30,preflight_probe=1,initial_pacing_i0=1,clock_synchronize_calls=n_sync,formula='formal n: magic=32+N+n',extra_alltoall_in_realign=False),first_logged_error_formal_iteration=minimum,formal_iterations=sorted({row['formal_iteration'] for row in rows}),boundary_reconstruction=dict(K=20,first_boundary_after_formal=20,failed_check_boundary_after_formal=40,first_boundary_succeeded_inference=minimum>20,second_boundary_new_B_written=False),early_errors=[row for row in rows if row['formal_iteration']==minimum],propagated_token_pattern=[row for row in rows if row['rank'] in [0,33,42]],source_sha256=hashlib.sha256(source.encode()).hexdigest(),limitations='Based on specified magic allocation contract and recorded driver call sequence. No hardware replay; logical magic order does not establish cross-card clock order or transport root cause. A failed Check returns before this boundary sets new BASE.')
(e/'segments-k20-magic-boundary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
