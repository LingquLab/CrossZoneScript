"""Recover saved low-disk inventory/preparation errors without repeating the phase."""
import json
from pathlib import Path
import prepare_memory_global_retry as memory
from prepare import jump

if __name__=='__main__':
 work=memory.setup.prepare.WORK;out=dict(read_only=True,test_relaunched=False,pc_saved={})
 for name in ['low-disk-cpu-inventory.json','mixed-offline-state.json','handoff-result.json','mixed-campaign-result.json']:
  p=work/name
  if p.is_file():out['pc_saved'][name]=json.loads(p.read_text(encoding='utf-8'))
 runs=next((p for p in Path(__file__).resolve().parents if p.name=='runs'),None)
 if runs:
  p=runs/'smallbs64-global128-c64-tmpfs-offline-20261215/2/execution/stderr.log'
  out['stderr_tail']=p.read_bytes()[-3500:].decode(errors='replace') if p.is_file() else None
 code='''from datetime import datetime,timezone
import json,pathlib
root=pathlib.Path(MEMORY_ROOT);old=pathlib.Path(PREVIOUS_ROOT);out={}
for name in ['offline-state.json','benchmark-state.json']:
 p=root/name
 if p.is_file():out[name]=json.loads(p.read_text())
p=old/'benchmark-state.json'
if p.is_file():
 state=json.loads(p.read_text());active=state.get('active_case',{})
 out['previous_campaign']={k:state.get(k) for k in ['stage','completed_bs','campaign_deadline_utc']}
 out['previous_campaign']['active']={k:active.get(k) for k in ['run_id','stage','run_signal_at_utc','test_started']}
out['observed_at_utc']=datetime.now(timezone.utc).isoformat()
print(json.dumps(out))
'''.replace('MEMORY_ROOT',repr(memory.cfg.ROOT)).replace('PREVIOUS_ROOT',repr(memory.setup.PREVIOUS_ROOT))
 out['saved']=jump(code,25)
 work.mkdir(parents=True,exist_ok=True)
 (work/'preparation-diagnostics.json').write_text(json.dumps(out,indent=2),encoding='utf-8')
 payload=json.dumps(out);assert len(payload.encode())<60000;print(payload)
