"""Wait only for existing run 5 receipts and independently verify both shapes."""
import json,runpy,time,sys
from pathlib import Path
d=Path('full5-132861d-20261223-090333')
def read(p):
    try:return json.loads(p.read_text(encoding='utf-8-sig'))
    except (FileNotFoundError,ValueError):return {}
end=time.monotonic()+880
while time.monotonic()<end:
    final=read(d/'result.json')
    if final:break
    time.sleep(5)
if final.get('status')=='PASS':
    assert final['run_id']==d.name and len(final['cases'])==2 and final['all_own_workers_exited']
    assert all((d/f'analysis-bs{b}.json').is_file() for b in (256,1024))
    runpy.run_path(str(Path(__file__).with_name('audit_saved_run5.py')),run_name='__main__')
else:
    nodes=read(d/'nodes-bs1024.json') or []
    print(json.dumps(dict(scope='Saved run5 terminal inspection only; two-case audit pending',status=final.get('status'),controller=read(d/'status.json'),detail=final.get('detail'),nodes=[(n['worker'],n['ssh_exit'],(n.get('result') or {}).get('all_own_rank_processes_exited')) for n in nodes])))
