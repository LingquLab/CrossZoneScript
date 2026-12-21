"""Inspect saved failed-segment kernel errors without running any test."""
from settings import load_request,evidence_dir
import json,re,collections,statistics
args,config=load_request();e=evidence_dir(config)
root=e/'cases/segments-r784-k20-r02';first=[];selected=[];groups=collections.Counter()
for log in root.glob('rank*.log'):
 rank=int(re.fullmatch(r'rank(\d+)\.log',log.name).group(1));text=log.read_text();errors=[]
 for line in text.splitlines():
  if 'A5 Grouped error' in line:
   f=dict(re.findall(r'(\w+)=([^ ]+)',line));errors.append(f);groups[(f.get('code'),f.get('core'),f.get('magic'),f.get('group'),f.get('peer'))]+=1
 if errors:first.append(dict(rank=rank,minimum_magic=min(int(f['magic'],0) for f in errors),error_count=len(errors)))
 if rank in [0,24,33,42,52]:selected.append(dict(rank=rank,errors=errors,last_context=text.splitlines()[-7:]))
result=dict(first_errors_by_rank=sorted(first,key=lambda x:x['rank']),groups=[dict(code=k[0],core=k[1],magic=k[2],group=k[3],peer=k[4],count=v) for k,v in groups.items()],selected=selected,note='No more W2/segment retries; record cycles are not used for cross-rank ordering. Boundary logs were buffered until batch end, so absence of SEGMENT_BOUNDARY records does not show zero completed boundaries.')
(e/'segments-k20-failure-audit.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
# Audit successful K0 and K10 only, without requiring failed K20 completion.
passed=[]
for label in ['segments-r784-k0','segments-r784-k10-r02']:
 summary=json.loads((e/'cases'/(label+'-summary.json')).read_text());assert summary['status']=='PASS';passed.append(summary['case'])
path=e/'segments-passed-audit-args.json';path.write_text(json.dumps(dict(args,cases=passed)))
import subprocess,sys
from pathlib import Path
subprocess.run([sys.executable,str(Path(__file__).parent/'audit_segments.py'),'--args-file',str(path)],check=True)
