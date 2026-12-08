import json,logging,shlex
from run_pod94_99 import parse_9499_hosts,ctr_exec,PYTHON_BIN,check_all_idle
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts();h,pw=entries[0]
code=r'''
import pathlib,json,re
p=pathlib.Path('/mnt/share/megamoe_ep64_integrated_e261/results/compare-bs128-20261208-105349')
rows=[]
for f in sorted(p.glob('base-node*.log')):
 text=f.read_text(errors='replace')
 first=[l[:500] for l in text.splitlines() if any(k in l for k in ('MegaMoE','timeout:','Timeout:','RuntimeError:','AssertionError:','EZ','EI','EE'))][:6]
 rows.append({'node':f.stem,'first_diagnostics':first})
text=(p/'base-node00.log').read_text(errors='replace')
pos=text.find('Traceback (most recent call last):')
print(json.dumps({'nodes':rows,'first_traceback_excerpt':text[pos:pos+3200] if pos>=0 else '', 'base_output_files':len(list(p.glob('base-rank*-seed*.pt')))}))
'''
rc,out,err=ctr_exec(h,u,pw,shlex.join([PYTHON_BIN,'-c',code]),timeout=40)
assert rc==0
print(out.strip())
print(json.dumps({'occupancy':check_all_idle(entries,u)}))
