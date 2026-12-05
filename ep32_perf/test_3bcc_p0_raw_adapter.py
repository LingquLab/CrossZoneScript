import sys,runpy,tempfile,json,types,contextlib
from pathlib import Path
sys.path.insert(0,'ep32_perf/resources')
a=runpy.run_path('ep32_perf/resources/p0_3bcc_input_audit.py')
ref=sys.argv[1] if len(sys.argv)>1 else '/users/lzq/workspace/DeepEP-ep16-3bcc-p0-diagnostic/tests/elastic/test_ep_low_latency.py'
st=a['load_reference'](ref)
argv=['--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-tokens','32','--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--ll-reference-profile','--ll-timer-iters','3','--skip-perf-test']
args=st['parse_args'](argv);st['validate_args'](args,16)
assert args.clock_align is False
ns=st['worker'].__globals__
assert ns['diagnostic_calls'] is st['diagnostic_calls']
events=[]
@contextlib.contextmanager
def cap(*x,**kw):yield kw['prepared']
fake_native=types.ModuleType('deep_ep._native');fake_native.require_native=lambda _:None
fake_ref=types.ModuleType('deep_ep.utils.ll_reference_profile');fake_ref.capture=cap
fake_torch=types.ModuleType('torch');fake_torch.__path__=[]
fake_dist=types.ModuleType('torch.distributed');fake_torch.distributed=fake_dist
sys.modules.update({'deep_ep._native':fake_native,'deep_ep.utils.ll_reference_profile':fake_ref,'torch':fake_torch,'torch.distributed':fake_dist})
ns.update(control_world=lambda _:16,compiled_group=lambda *_:16,completion_boundary=lambda _:events.append('sync'),enqueue_exp_prefix=lambda _:None,agree_check=lambda fn,*_:fn(),comparison_metadata=lambda *_:{},routing_metadata=lambda *_:{},case_config=lambda *_:{},sampling_protocol=lambda _:'stub')
class Output:
 def current_stream_wait(self):events.append('wait')
class Trace:
 def complete(self,*,raw_path,metadata):
  assert raw_path.is_absolute() and raw_path.name.endswith('.raw.json');self.rawpath=raw_path
  raw_path.parent.mkdir(parents=True,exist_ok=True);raw_path.write_text(json.dumps(metadata));events.append('raw')
  if self.fail:raise ValueError('parse fixture failure')
  events.append('parse')
 def save(self,path,metadata):
  assert path!=self.rawpath and self.rawpath.exists();events.append('report')
with tempfile.TemporaryDirectory() as d:
 args.run_directory=d;args.case_id=0;args.reference_route_sha256='f659b94843708961e99922d5200b02a18625f28a7bab956baeae5e80edeb9601';args.reference_profile_seed=0
 def invoke():events.append('invoke');return [Output()]
 traces=[Trace() for _ in range(3)]
 for t in traces:t.fail=False
 ns['diagnostic_calls'](object(),invoke,lambda _:events.append('check'),args,'dispatch',0,256,'normal',prepared=traces,prelude_buffers=(None,None))
 assert events.count('invoke')==3 and events.count('report')==3
 assert [e for e in events if e in ['raw','parse','check','report']]==['raw','parse','check','report']*3
 traces=[Trace()];traces[0].fail=True;args.case_id=1;events.clear()
 try:ns['diagnostic_calls'](object(),invoke,lambda _:events.append('check'),args,'dispatch',0,256,'normal',prepared=traces,prelude_buffers=(None,None))
 except ValueError as e:assert str(e)=='parse fixture failure'
 else:raise AssertionError('failure must stop')
 assert traces[0].rawpath.exists() and 'report' not in events and 'check' not in events
print('3 CPU checks PASS: actual ST argv; actual adapted diagnostic_calls raw->parse->check->report x3; parse failure retains raw and stops')

remote=Path('ep32_perf/ep16_79_3bcc_p0_capture_remote.py').read_text()
assert "REV='1038dbb4fdd16412d4bfa51ea93fa0e81d55ed21'" in remote
assert '--clock-align' not in remote and "assert MODE=='counts'" in remote
print('Capture immutable revision/no-clock/counts-only identity PASS')
