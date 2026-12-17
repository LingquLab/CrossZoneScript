from connection import jump
from prepare import work
raise SystemExit(jump(r"""
ssh -T -o BatchMode=yes root@7.248.102.57 'cd WORK && python3 -' <<'PY'
import re,collections,pathlib
for tag in ('ab03-6bc6452','ab05-fd2f546','c101-fd2f546','c102-fd2f546'):
 d=pathlib.Path(tag)
 logs=sorted(d.glob('node*/out.log'))
 print(tag,len(logs),'logs',len(list(d.glob('node*/results/phase/*/*.npy'))),'traces')
 counts=collections.Counter()
 states=collections.defaultdict(list)
 for p in logs:
  data=p.read_text(errors='ignore')
  for m in re.finditer(r'(?i)(?:error code\s*(?:is|=|:)?\s*|error\s+)(0x[a-f0-9]+|[0-9]+)\b',data):counts[m[1]]+=1
  for key in ('aiv1 timeout','retire_urma timeout','inbox timeout','send timeout','local timeout','SIMT','out of bound','ub address','aivec error','aicore error','task timeout','vector core','MTE error'):
   counts[key]+=data.lower().count(key.lower())
  for m in re.finditer(r'MegaMoE ([a-zA-Z0-9_ ]{1,48}timeout): ([a-zA-Z0-9_= ]{4,170})',data):
   states[m[1]].append(m[2])
  if p.parent.name=='node57':
   print('where',re.findall(r'File "[^"]*/(megamoe_[a-z_]+\.py|clock_align.py|test_mega_moe.py)", line (\d+)',data)[:8])
   msgs=re.findall(r'(?i)(?:errorStr|error msg|error info|error message|fault kernel_name|error type)\s*[:=]\s*([a-z0-9_., /-]{3,110})',data)
   print('details',list(dict.fromkeys(msgs))[:4])
 print('counts',[(k,v) for k,v in counts.most_common(18) if v])
 for k,v in list(states.items())[:5]:print(k,len(v),v[:2])
PY
""".replace("WORK",work)))
