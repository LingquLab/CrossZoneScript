"""Read action receipts and the currently observed HCCL process tree; no signals or tests."""
import json
from pathlib import Path
import socket

assert socket.gethostname()=='root-184'
root=Path('/root/ubx-ep16-urma-ccfe74629aad');receipt=root/'bs512-path-control-cleanup.json'
result={'host':'root@90.90.93.184','read_only':True,'npu_work_launched':False,'signals_sent':0,
        'cleanup_receipt_exists':receipt.is_file(),'partial_receipt_exists':receipt.with_suffix('.tmp').exists()}
if receipt.is_file():
    assert receipt.stat().st_size<64000
    result['cleanup_receipt']=json.loads(receipt.read_text())
expected={855029:'7958182',900602:'8036944',900603:'8036944',900605:'8036944',900607:'8036944',900609:'8036944'}
rows={}
for directory in Path('/proc').iterdir():
    if not directory.name.isdecimal():continue
    row=process(int(directory.name))
    if 'ppid' in row:rows[row['pid']]=row
descendants=set();pending=[855029]
while pending:
    parent=pending.pop()
    children={pid for pid,row in rows.items() if row['ppid']==parent}-descendants
    descendants.update(children);pending.extend(children)
selected=set(expected)|descendants
assert len(selected)<=64,'unexpectedly large test process tree'
result['processes']=[]
for pid in sorted(selected):
    row=rows.get(pid,{'pid':pid,'exists':False})
    row['previous_start_matches']=row.get('start')==expected.get(pid) if pid in expected else None
    if row.get('exists',True):
        directory=Path('/proc')/str(pid)
        try:
            row['executable_basename']=(directory/'exe').resolve().name
            row['cwd_basename']=(directory/'cwd').resolve().name
            arguments=[part.decode(errors='replace') for part in (directory/'cmdline').read_bytes().split(b'\0') if part]
            row['script_basenames']=[Path(arg).name for arg in arguments if arg.endswith(('.py','.sh'))][:3]
            row['hydra_proxy_in_arguments']=any('hydra_pmi_proxy' in arg for arg in arguments)
        except OSError:row['metadata_read_failed']=True
    result['processes'].append(row)
result['additional_descendant_pids']=sorted(descendants-set(expected))
current=sample()
result['busy']=[[row['device'],row.get('pids',[])] for row in current['devices'] if row['state']=='busy']
result['unknown']=[row['device'] for row in current['devices'] if row['state']=='unknown']
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<16000
(root/'bs512-path-control-cleanup-recovery.json').write_text(output)
print(output)
