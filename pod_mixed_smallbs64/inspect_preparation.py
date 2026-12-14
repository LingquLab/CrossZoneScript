"""Read saved mixed-Pod offline failure evidence without repeating deployment."""
import json
from pathlib import Path
from prepare import WORK,jump
import mixed_config as cfg

TASK='smallbs64-mixed-pods-offline-deploy-20261214'

def main():
    out=dict(stage='mixed_pods_saved_offline_diagnostics',read_only=True,test_relaunched=False,pc_saved=None)
    path=WORK/'mixed-offline-state.json'
    if path.is_file():out['pc_saved']=json.loads(path.read_text(encoding='utf-8'))
    runs=next((p for p in Path(__file__).resolve().parents if p.name=='runs'),None)
    if runs:
        capture=runs/TASK/'1'/'execution';out['capture_files']=[]
        for path in capture.iterdir() if capture.is_dir() else []:
            if path.is_file():
                row=dict(name=path.name,bytes=path.stat().st_size)
                if path.name=='stderr.log':row['tail']=path.read_bytes()[-5000:].decode(errors='replace')
                out['capture_files'].append(row)
    code='''from datetime import datetime,timezone
import json,pathlib
root=pathlib.Path(ROOT_VALUE);out={}
for name in ['offline-state.json','original-deadline.json','benchmark-state.json']:
 p=root/name
 if p.is_file():out[name]=json.loads(p.read_text())
out['observed_at_utc']=datetime.now(timezone.utc).isoformat()
print(json.dumps(out))
'''.replace('ROOT_VALUE',repr(cfg.ROOT))
    out['saved']=jump(code,30)
    payload=json.dumps(out);assert len(payload.encode())<60000
    print(payload)


if __name__=='__main__':
    main()
