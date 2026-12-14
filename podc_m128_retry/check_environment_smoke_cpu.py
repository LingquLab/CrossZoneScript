"""No hardware: one BS256 case, strict result validation and failure cleanup."""
import ast,contextlib,io,json,tempfile
from pathlib import Path
from unittest.mock import patch
import controller,environment_smoke
from check_summary_cpu import records


def scenario(fail):
 rows=records(256);calls=[]
 if fail:rows[0].update(pass_=False,stage='correctness',error_type='RuntimeError',error='507015')
 class Client:
  returncode=1 if fail else 0
  def communicate(self,timeout):return ('','')
 def acquire(args):calls.append(args);assert args[:3]==['m128','256','baseline'];return [Client() for _ in range(8)],[{}]
 def collect(host,node,run):return dict(rows=rows[node*8:(node+1)*8],log='worker.log')
 def inspect(host,source,timeout):ast.parse(source);return dict(active_task_processes=[])
 with tempfile.TemporaryDirectory() as directory:
  root=Path(directory);(root/'deployment-state.json').write_text(json.dumps(dict(pass_=True,commits={'m128':rows[0]['commit']})))
  with patch.object(environment_smoke.prepare,'ROOT',str(root)),patch.object(controller,'acquire',side_effect=acquire),patch.object(controller,'collect',side_effect=collect),patch.object(controller,'ssh',side_effect=inspect),patch.object(controller,'occupancy',return_value=dict(summary=dict(idle=64,busy=0,unknown=0))),contextlib.redirect_stdout(io.StringIO()) as capture:
   try:exec(environment_smoke.remote_source(),{})
   except SystemExit as exc:assert exc.code==int(fail)
  result=json.loads(capture.getvalue());assert result['pass_'] is (not fail) and len(calls)==1 and result['rank_count']==64
  assert len(result['cleanup'])==8 and result['postflight']['summary']['idle']==64
  assert (root/'environment-smoke-state.json').is_file()
  if not fail:assert result['case']['metrics']['mean_us']==187.5
  else:assert result['failed_ranks'][0]['error']=='507015'


def main():
 scenario(False);scenario(True)
 def preparation():print(json.dumps(dict(pass_=False)));return 1
 with patch.object(environment_smoke.prepare,'main',side_effect=preparation),patch.object(environment_smoke.prepare,'jump') as jump,contextlib.redirect_stdout(io.StringIO()):
  assert environment_smoke.main()==1 and not jump.called
 print(json.dumps(dict(pass_=True,npu_initialized=False,checks=['one BS256 launch only','original m128 schema and 64-rank result','kernel failure retained without retry','all-node cleanup checked','offline failure prevents resource wait'])))

if __name__=='__main__':main()
