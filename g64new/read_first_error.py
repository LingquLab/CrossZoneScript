"""Saved rank-local first errors; no uncalibrated cross-rank cycle ordering."""
from settings import load_request,evidence_dir
import json,re,collections
args,config=load_request();e=evidence_dir(config);root=e/'cases/new-primary-scan02'
counts=collections.Counter();rows=[];earliest=[]
for p in sorted(root.glob('rank*.log')):
 rank=int(re.fullmatch(r'rank(\d+)\.log',p.name).group(1));text=p.read_text();found=[]
 for line in text.splitlines():
  if 'A5 Grouped error' in line:
   fields=dict(re.findall(r'(\w+)=([^ ]+)',line));counts[(fields.get('code'),fields.get('core'),fields.get('peer'))]+=1;found.append(fields)
 if found:earliest.append(dict(rank=rank,minimum_magic=min(int(f['magic'],0) for f in found),logged_error_count=len(found)))
 if rank in [0,32,33,34,63]:
  rows.append(dict(rank=rank,first_errors=found if rank==33 else found[:4],tail=text.splitlines()[-5:]))
result=dict(earliest_magic_by_rank=earliest,error_groups=[dict(code=k[0],core=k[1],peer=k[2],count=v) for k,v in counts.items()],selected=rows,note='No calibrated model in failed prewarmup: local cycles cannot order errors across ranks; effective measured configs=0; do not amortize the failure over planned configs.')
(e/'new-primary-scan02-first-errors.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
