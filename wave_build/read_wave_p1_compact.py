"""Read current receipts only; emit at most 4KiB and never replay tests."""
import json,runpy,sqlite3,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
session=next(p for p in HERE.parents if p.name=='b563aca5-0ce4-4be7-b332-a335815c49c0')
root=session/'monitoring/ep16-wave-p1-5137dd7'
p=root/'state.json'
report=dict(read_only=True,device_launch=False,monitor_exists=p.is_file())
dbpath=session/'bridge.sqlite3'
if dbpath.is_file():
    with sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True,timeout=10) as db:
        count,largest=db.execute('SELECT count(*),max(length(CAST(text AS BLOB))) FROM outbox WHERE sent=0').fetchone()
    report['pending_outbox']=dict(count=count,largest_bytes=largest or 0)
if p.is_file():
    state=json.loads(p.read_text())
    report.update(monitor_status=state.get('status'),updated_at=state.get('updated_at'),revision=state.get('revision'))
    if state.get('benchmark_root'):
        host=state['selected_host'];assert host in ['90.90.93.79','90.90.93.81','90.90.93.188']
        code='ROOT='+repr(state['benchmark_root'])+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+r'''
import json
from pathlib import Path
state=json.loads((Path(ROOT)/'benchmark-receipt.json').read_text())
active=state.get('active')
exists=(Path('/proc')/str(active['pid'])).exists() if active and isinstance(active.get('pid'),int) else None
print(json.dumps(summarize(state,exists),separators=(',',':')))
'''
        find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
        q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=90)
        (root/'compact-read.stdout.log').write_text(q.stdout)
        (root/'compact-read.stderr.log').write_text(q.stderr)
        assert q.returncode==0,'Read failed; inspect local compact-read log without replay'
        report['benchmark']=json.loads(q.stdout)
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
