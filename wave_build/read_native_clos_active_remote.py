import json,os
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-native-clos-c10a407-host84-check-v1')
p=json.loads((root/'check-receipt.json').read_text())
pid=p.get('active',{}).get('pid');alive=False;proc_state=None;exit_code=None
if pid:
 try:
  fields=(Path('/proc')/str(pid)/'stat').read_text().split();proc_state=fields[2];alive=proc_state!='Z';exit_code=fields[51] if proc_state=='Z' and len(fields)>51 else None
 except FileNotFoundError:pass
out=dict(read_only=True,device_launch=False,test_reexecuted=False,status=p.get('status'),active=dict(pid=pid,alive=alive,state=proc_state,zombie_exit_status=exit_code),cases=[])
for bs in (256,512):
 files=list((root/('bs'+str(bs))).glob('rank-*/bs-*-correctness.json'))
 records=[json.loads(f.read_text()) for f in files]
 log=root/('bs'+str(bs)+'.log');lines=log.read_text(errors='replace').splitlines() if log.exists() else []
 selected=[s[:350] for s in lines if any(w in s for w in ('RuntimeError:','AssertionError:','ValueError:','ImportError:','error:','Error:'))]
 inspections=[r.get('clos_urma_inspection',{}) for r in records]
 out['cases'].append(dict(bs=bs,correctness_files=len(files),exact_ranks=sum(r.get('correctness')=='PASS' for r in records),signed_replays=sorted({r.get('signed_replays',0) for r in records}),active_jettys=sorted({r.get('active',0) for r in inspections}),allocated=sorted({r.get('allocated',0) for r in inspections}),log_bytes=log.stat().st_size if log.exists() else 0,first_errors=selected[:4],tail=lines[-3:] if not selected else []))
text=json.dumps(out,separators=(',',':'));assert len(text.encode())<4096;print(text)
