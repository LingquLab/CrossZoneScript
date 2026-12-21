"""Recover bounded saved case evidence without hardware commands."""
from settings import load_request,evidence_dir
import json,re,collections
args,config=load_request();e=evidence_dir(config)
for label in args['labels']:
 assert re.fullmatch('[A-Za-z0-9_.-]+',label)
 p=e/'cases'/(label+'-summary.json')
 print(json.dumps(dict(label=label,summary=json.loads(p.read_text()) if p.exists() else None)),flush=True)
 p=e/'cases'/(label+'-run.err')
 if p.exists() and p.stat().st_size:print(json.dumps(dict(label=label,stderr_tail=p.read_text(errors='replace')[-1500:])),flush=True)
 examples=[];counts=collections.Counter();end_samples=[]
 for log in sorted((e/'cases'/label).glob('rank*.log')):
  rank=int(re.fullmatch(r'rank(\d+)\.log',log.name).group(1));text=log.read_text(errors='replace')
  for key in ['CHECK','SAMPLE','CONFIG_START','CONFIG_END','CLOCK_MODEL','CLOCK_SCHEDULE','INITIAL_PACING','SEGMENT_END','SEGMENT_BOUNDARY','PASS']:
   counts[key]+=len(re.findall('^'+key+' ',text,re.M))
  bad=[s for s in text.splitlines() if re.search(r'FAIL |MISMATCH|A5 Grouped error',s)]
  if bad or rank in [0,33]:examples.append(dict(rank=rank,errors=bad[:4],tail=text.splitlines()[-4:]))
  if rank==0:end_samples=[s for s in text.splitlines() if s.startswith(('SEGMENT_END ','SEGMENT_BOUNDARY '))][-4:]
 print(json.dumps(dict(label=label,record_counts=dict(counts),examples=examples[:6],rank0_segment_tail=end_samples)),flush=True)
