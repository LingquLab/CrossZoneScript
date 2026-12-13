from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
source=Path('ep64-ab/base-small-controller.py').read_text(encoding='utf-8')
separator='try:\n for step in range(2):'
assert separator in source
scope={}
exec(source.split(separator)[0],scope)
def check(node):
 r=scope['gate'](node)
 known=r.get('exit')==0 and not r.get('error') and isinstance(r.get('idle'),int)
 return {'node':node,'known':known,'idle_cards':r.get('idle') if known else None}
try:
 with ThreadPoolExecutor(8) as pool:rows=list(pool.map(check,range(8)))
 print(json.dumps({'checked_utc':datetime.now(timezone.utc).isoformat(),'nodes':rows,'all_64_idle':all(r['known'] and r['idle_cards']==8 for r in rows)},separators=(',',':')))
finally:
 for c in scope['clients']:c.close()
 scope['j'].close()
