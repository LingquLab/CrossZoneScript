"""Isolate the same production token compute from FM/Clos payload transport."""
import runpy,subprocess,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'check_host84_token_v1.py'),run_name='load_only')
code=ns['code'];code=code.replace('ep16-token-739850c-host84-check-v1','ep16-token-739850c-host84-local-check-v3').replace('planned=2','planned=1').replace('for bs in (256,512):','for bs in (256,):')
needle="  fixture=Path(prepared['harness']).parent/'token_combine_fixture.py';text=fixture.read_text()"
inject=r'''
  fixture=Path(prepared['harness']).parent/'token_combine_fixture.py'
  fixture.write_text("""from wave_combine_fixture import WaveAdapter

def prepare_token(buffer,handle,expert,output_bs,reference,routes,args,rank):
 import torch
 from deep_ep._runtime import runtime_of
 from deep_ep._native import require_native
 from deep_ep.ep16_token import TokenCombine
 runtime=runtime_of(buffer)
 bs=output_bs
 ranks=[[[source]*8 for token in range(bs)] for source in range(16)]
 weights=[[[0.125]*8 for token in range(bs)] for source in range(16)]
 rows=[[(source,token,k,token*8+k) for token in range(bs) for k in range(8)] for source in range(16)]
 token=TokenCombine.from_metadata(require_native('token local probe'),runtime.native,runtime.stream,ranks,weights,rows)
 try:
  rows=bs*8
  registered=token.allocate_registered_expert_view(rows)
  pattern=(torch.arange(3584,device=expert.device,dtype=torch.float32)%16/16).bfloat16()
  torch.npu.synchronize()
  with torch.npu.stream(runtime.stream):registered.copy_(pattern.expand(rows,-1))
  runtime.stream.synchronize()
  output=torch.empty((bs,3584),dtype=torch.bfloat16,device=expert.device)
  return WaveAdapter(token,registered,output,runtime.stream)
 except Exception:
  runtime.stream.synchronize();token._prepared=None;raise
""")
  entry=Path(prepared['harness']);harness=entry.read_text()
  anchor='                expert = wave.expert'
  assert harness.count(anchor)==1
  harness=harness.replace(anchor,anchor+"\n                expected = (torch.arange(3584,device=expert.device,dtype=torch.float32)%16/16).bfloat16().expand(bs,-1).clone().cpu()")
  marker='    reference.agree_check(lambda: torch.testing.assert_close(eager.cpu(), expected, **tolerance), args, rank)'
  diagnostic="    if rank == 0:\n        print('TOKEN_LOCAL_SYNTHETIC '+json.dumps(dict(input=expert[:1,:8].cpu().float().tolist(),output=eager[:1,:8].cpu().float().tolist(),expected=expected[:1,:8].float().tolist())),flush=True)\n"
  assert harness.count(marker)==1
  harness=harness.replace(marker,diagnostic+marker)
  entry.write_text(harness)
  text=fixture.read_text()
'''
assert code.count(needle)==1;code=code.replace(needle,inject)
# The check wrapper writes and validates inspection evidence even with zero traffic.
# Its insertion anchor is deliberately retained in the local fixture.
code=code.replace("needle='    try:\\n        rows ='", "needle=' try:\\n  rows='") if False else code
# Existing injector expects indentation from original fixture; normalize only its literal anchor/insertion.
code=code.replace("needle='    try:\\n        rows ='","needle=' try:\\n  rows='")
# Replace injected instrumentation as a standalone line before the local try.
a='    import json\\n    destination =';b=' import json\\n destination ='
code=code.replace(a,b).replace("\\n    destination.mkdir", "\\n destination.mkdir").replace("\\n    (destination/", "\\n (destination/").replace("\\n    try:\\n        rows =", "\\n try:\\n  rows=")
compile(code,'token-local-check','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=1800)
 Path('token-local.stdout.log').write_text(q.stdout);Path('token-local.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Local token diagnostic stopped; preserve evidence: '+q.stdout[:3000])
 d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==1;print(q.stdout.strip())
