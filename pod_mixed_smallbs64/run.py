"""Deploy the scheduler before resource waits, preserving the original deadline."""
import base64
import json
from pathlib import Path
import sys
import mixed_config as cfg
from prepare import WORK
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump


def source():
    server=(Path(__file__).parent/'campaign_server.py').read_bytes()
    return '''from datetime import datetime,timezone
import base64,json,pathlib,subprocess
root=pathlib.Path(MIX_ROOT)
ready=json.loads((root/'offline-state.json').read_text());assert ready['pass_'] and len(ready['prepared_groups'])>=2
remaining=(datetime.fromisoformat(ready['deadline_utc'])-datetime.now(timezone.utc)).total_seconds()
assert 0<remaining<=7200,'Original deadline reached'
assert not (root/'benchmark-state.json').exists(),'Inspect existing mixed campaign before replay'
(root/'runtime/campaign_server.py').write_bytes(base64.b64decode(SERVER_BYTES))
p=subprocess.run(['python3','-B',str(root/'runtime/campaign_server.py')],capture_output=True,text=True,timeout=remaining+120)
assert p.stdout.strip(),'No campaign summary; inspect saved state before replay: '+p.stderr[-1800:]
print(json.dumps(json.loads(p.stdout)))
'''.replace('MIX_ROOT',repr(cfg.ROOT)).replace('SERVER_BYTES',repr(base64.b64encode(server).decode()))


if __name__=='__main__':
    cleanup=Path('D:/7_server_check/crose-zone/podc-m128-smallbs64-948612e9/campaign-orphan-cleanup.json')
    old=json.loads(cleanup.read_text(encoding='utf-8'))
    assert old['pass_'] and len(old['nodes'])==8 and all(not row['remaining'] for row in old['nodes'])
    result=jump(source(),7400)
    (WORK/'mixed-campaign-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    raise SystemExit(0 if result['pass_'] else 1)
