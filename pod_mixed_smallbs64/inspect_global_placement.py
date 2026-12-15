"""Read all 128 devices and current campaign stage without changing the test."""
import json
from pathlib import Path
import sys
import status_retry_20261215 as current
from prepare import WORK,jump
sys.path.insert(0,str(Path(__file__).parent.parent/'green_pods'))
import check_status
import deploy_status

if __name__=='__main__':
 hosts=json.loads((Path(check_status.__file__).parent/'status_payload/all-pods-env-list.json').read_text())['environments']
 code=check_status.REMOTE.replace('HOSTS_VALUE',repr(hosts)).replace('OWNERSHIP_VALUE',repr(deploy_status.OWNERSHIP))
 result=dict(read_only=True,test_relaunched=False,global_occupancy=jump(code,125),campaign=jump(current.source(),20))
 (WORK/'global-placement-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
