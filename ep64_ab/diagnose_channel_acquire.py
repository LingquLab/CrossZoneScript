import json,logging,shlex
from run_pod94_99 import parse_9499_hosts,ctr_exec,PYTHON_BIN
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts();h,pw=entries[0]
code=r'''
import pathlib,json,re
run=pathlib.Path('/mnt/share/megamoe_ep64_integrated_e261/results/compare-bs256-20261208-103544')
text=(run/'candidate-node00.log').read_text(errors='replace')
pids=set(re.findall(r'(?:process |PID:)(\d+)',text))
report={'api_errors':[l[:1400] for l in text.splitlines() if 'RuntimeError:' in l or 'HCCL' in l and any(k in l.lower() for k in ('error','fail','ret','result'))][:6], 'process_ids':sorted(pids),'plog':[]}
files=[]
for base in ('/root/ascend/log/debug/plog','/root/ascend/log/plog','/var/log/npu/slog/host-0'):
 p=pathlib.Path(base)
 if p.exists(): files.extend(f for f in p.glob('*') if f.is_file() and any(pid in f.name for pid in pids))
for f in sorted(files,key=lambda x:x.stat().st_mtime,reverse=True)[:8]:
 with f.open('rb') as h:
  h.seek(max(0,f.stat().st_size-100000));tail=h.read().decode('utf-8','replace')
 lines=[l[:700] for l in tail.splitlines() if '10:36:' in l and any(k in l.lower() for k in ('error','fail','channelacquire','errno'))][-8:]
 if lines:report['plog'].append({'file':str(f),'errors':lines})
print(json.dumps(report))
'''
rc,out,err=ctr_exec(h,u,pw,shlex.join([PYTHON_BIN,'-c',code]),timeout=40)
assert rc==0
print(out.strip())
