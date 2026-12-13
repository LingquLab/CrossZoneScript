"""Regression: original m128 records lack fast-start fields; resume must skip BS256."""
import contextlib,copy,io,json,tempfile
from pathlib import Path
from unittest.mock import patch
import controller


def records(bs):
 return [dict(rank=r,branch='m128',bs=bs,mode='baseline',pass_=True,stage='complete',world=64,commit='409f609c672d16b368ea97001daa91b7e8c94012',source_modified=False,source_patch=None,output_verified_after_measurement=True,correctness=dict(rounds=3,finite_output='PASS',repeated_output='PASS',mte_reference='PASS',expert_counts='PASS'),durations_us=[100+r+i for i in range(50)],clock_samples=[dict(reference_cycle=10000+i) for i in range(50)],verified_aligned_launches=106,max_measured_release_skew_us=.001,max_calibration_error_bound_us=2) for r in range(64)]


def main():
 rows=records(256);case=controller.summarize(list(reversed(rows)),'m128',256,'baseline')
 assert case['metrics']['mean_us']==187.5 and abs(case['metrics']['p95_us']-209.55)<1e-9
 assert case['round_max_us']==list(range(163,213))
 invalid=[rows[:-1]]
 for field in ['nan','output','clock','rank']:
  changed=copy.deepcopy(rows)
  if field=='nan':changed[0]['durations_us'][0]=float('nan')
  elif field=='output':changed[0]['output_verified_after_measurement']=False
  elif field=='clock':changed[0]['clock_samples'][3]['reference_cycle']+=1
  else:changed[0]['rank']=1
  invalid.append(changed)
 for malformed in invalid:
  try:controller.summarize(malformed,'m128',256,'baseline')
  except AssertionError:pass
  else:raise AssertionError('Invalid saved records accepted')
 new=records(1024);calls=[]
 class Client:
  returncode=0
  def communicate(self,timeout):return ('','')
 with tempfile.TemporaryDirectory() as directory:
  root=Path(directory);(root/'deployment-state.json').write_text(json.dumps(dict(pass_=True,commits={'m128':rows[0]['commit']})))
  case.update(run_id='saved-bs256',recovered_from_saved_records=True)
  def acquire(args):
   calls.append(args);assert args[1]=='1024';return [Client() for _ in range(8)],[{}]
  def collect(host,node,run):return dict(rows=new[node*8:(node+1)*8],log='saved.log',abort_request=None)
  with patch.object(controller,'ROOT',root),patch.object(controller,'acquire',acquire),patch.object(controller,'collect',collect),patch.object(controller,'occupancy',return_value=dict(summary=dict(idle=64,busy=0,unknown=0))),contextlib.redirect_stdout(io.StringIO()) as output:
   assert controller.main(resume=[case])==0
  state=json.loads(output.getvalue());assert state['pass_'] and [c['bs'] for c in state['cases']]==[256,1024] and len(calls)==1
 print(json.dumps(dict(pass_=True,npu_initialized=False,checks=['original m128 schema','rank maximum statistics','reject incomplete or invalid records','resume launches BS1024 only'])))

if __name__=='__main__':main()
