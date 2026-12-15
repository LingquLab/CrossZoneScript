"""Read saved controller counters only. No admission, worker launch or cleanup."""
import argparse
import json
from pathlib import Path
import re
from prepare import jump

READ = """
from pathlib import Path
import time, json
root=Path('/tmp/dispatch-3a04090e')/run
path=root/'status.json'
for attempt in range(6):
    try:
        report=json.loads(path.read_text())
        assert report['run']==run
        keep=('run','revision','started','state','checked_at','polls','occupancy','launch_holds','other_launch_nodes','skipped_gaps','longest_skipped_s','stable_idle_seconds','owned_remaining','epoch')
        result={k:report[k] for k in keep if k in report}
        result['age_s']=int(time.time()-path.stat().st_mtime)
        print(json.dumps(result))
        break
    except (FileNotFoundError,json.JSONDecodeError):
        time.sleep(1)
else:
    print(json.dumps(dict(run=run,state='NO_SNAPSHOT')))
"""

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    assert re.fullmatch('dispatch-3a04090e-[rf][0-9]{2}',args['run'])
    print(json.dumps(jump(args,'run='+repr(args['run'])+'\n'+READ,30)))
