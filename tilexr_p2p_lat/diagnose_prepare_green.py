"""Read the saved CPU build receipt without rebuilding or starting devices."""
import json, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent.parent/'ep16_smoke'))
from auth import run_jump
code="""import json
from pathlib import Path
p=Path('/dev/shm/tilexr-p2plat-prepare-4abdd6b8-v1/result.json')
r=json.loads(p.read_text());r['read_only']=True;print(json.dumps(r))
"""
r=json.loads(run_jump('python3 -',input_data=code.encode(),timeout=30))
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-p2plat-162582-20261216');base.mkdir(exist_ok=True,parents=True)
(base/'diagnose-prepare-v1.json').write_text(json.dumps(r,indent=2),encoding='utf-8')
print(json.dumps(r))
