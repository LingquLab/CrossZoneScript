"""List aggregate performance evidence in the two known EP32 dual-landing bundles; never read trace events."""
import json
import os
from pathlib import Path

root=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')
report=[]
for name in ('dense-core-total-e0dad77','hidden-scales-3sge-a860371'):
 base=root/name;entries=[]
 if base.is_dir():
  for directory,dirs,files in os.walk(base,followlinks=False):
   current=Path(directory);depth=len(current.relative_to(base).parts)
   dirs[:]=[d for d in dirs if depth<5 and not (current/d).is_symlink()]
   for filename in files:
    p=current/filename
    if not filename.endswith(('.json','.md','.csv')) or ('trace' in filename.lower() and 'manifest' not in filename.lower()) or filename in ('cores.csv','rounds.csv'):continue
    if len(entries)>=35:continue
    row=dict(file=str(p.relative_to(base)),bytes=p.stat().st_size)
    if p.suffix=='.json' and p.stat().st_size<2000000:
     try:
      value=json.loads(p.read_text(encoding='utf-8'))
      if isinstance(value,dict):row['keys']=list(value)[:18]
     except (ValueError,UnicodeError):pass
    entries.append(row)
 report.append(dict(bundle=str(base),exists=base.is_dir(),entries=entries))
output=json.dumps(report,separators=(',',':'));assert len(output.encode())<11000
print(output)
