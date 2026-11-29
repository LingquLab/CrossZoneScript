"""Read exact final-case worker diagnostics and artifact comparisons, without launching."""
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION, claim_owner
from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
assert claim_owner('final_verify')['owns']
comparisons = json.loads(pathlib.Path('ep32-final-artifact-comparison.json').read_text())
remote = r'''
import collections,json,pathlib,sys
root=pathlib.Path(sys.argv[1]);base=root/'results/dispatch-deepep-rdma-bs32-02-host0'
counts=collections.Counter();samples=[];worker='';controller=''
for rank in sorted(base.glob('rank*')):
 path=rank/'failure-flags.json'
 if path.exists():
  data=json.loads(path.read_text())
  for q in data.get('sender_qps',[]):
   counts[(q.get('state_copy_error'),q.get('error'),q.get('syndrome'))]+=1
   if not samples and q.get('queue')=='sender':samples.append([q.get(k) for k in ('producer','completed','cq_consumer','pending_wrs')])
 log=rank/'worker.log'
 if log.exists() and not worker:
  lines=log.read_text(errors='replace').splitlines()
  selected=[line for line in lines if any(word in line for word in ('completion:','ERROR','failed','status='))]
  if selected:worker=selected[-1][-120:]
log=root/'dispatch-deepep-rdma-bs32-02-host0-controller.log'
if log.exists():
 selected=[line.strip() for line in log.read_text(errors='replace').splitlines() if line.startswith(('AssertionError:','RuntimeError:','OSError:','ValueError:'))]
 if selected:controller=selected[-1][:100]
tails=[]
for rank in ('rank0','rank1'):
 path=base/rank/'worker.log'
 lines=path.read_text(errors='replace').splitlines() if path.exists() else []
 tails.append({'rank':rank,'tail':[line[-90:] for line in lines[-2:]]})
print(json.dumps({'tails':tails,'controller':controller}))
'''
p = subprocess.run(['ssh', *ssh_options(), 'root@90.90.93.86', 'python3', '-',
                    '/root/deepep-rdma-' + REVISION[:12]], input=remote.encode(), capture_output=True, timeout=40)
pathlib.Path('ep32-final-failure-details.log').write_bytes(p.stdout+p.stderr)
assert p.returncode == 0
result = {'kernel_same':all(c['matches_qualified']['ubx_dispatch_ep32.o'] for c in comparisons),
          'barrier_same':all(c['matches_qualified']['ubx_dispatch_round_barrier.o'] for c in comparisons),
          **json.loads(p.stdout)}
output = json.dumps(result,separators=(',',':'))
assert len(output.encode()) <= 500
print(output)
