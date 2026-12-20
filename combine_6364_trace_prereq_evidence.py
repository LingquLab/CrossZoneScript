"""Read the precise pre-launch assertion inputs; do not repeat the test."""
from pathlib import Path
import json
import re
import combine_ep16_correctness as runner

prepared=json.loads(Path('combine-6364-trace-prepared.json').read_text(encoding='utf-8'))
expected={key:prepared['builds'][0][key]['sha256'] for key in ['combine.o','combine_distributed_host']}
CODE=r'''from pathlib import Path
import hashlib,json,shutil
root=Path(destination)
artifacts={}
for name,wanted in expected.items():
    path=root/'.build/pooled_combine_trace'/name
    actual=hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    artifacts[name]={'exists':path.is_file(),'hash_match':actual==wanted,'sha256':actual}
disk=shutil.disk_usage('/home/cyj')
runs=sorted(Path('/home/cyj').glob('combine-63-ep8-trace-evidence-*'),key=lambda path:path.stat().st_mtime,reverse=True)[:3]
receipts=[{'directory':str(path),'receipt_exists':(path/'profile/receipt.json').is_file(),
           'summary_exists':(path/'profile/node-summary.json').is_file()} for path in runs]
print('CZD_TRACE_PREREQUISITES '+json.dumps({'host':host,'artifacts':artifacts,'free_bytes':disk.free,'total_bytes':disk.total,'runs':receipts}))
'''
code='host="7.248.102.63"\ndestination='+repr(prepared['destination'])+'\nexpected='+repr(expected)+'\n'+CODE
report=runner.remote_program('7.248.102.63',code,'CZD_TRACE_PREREQUISITES ',45)
log=Path('combine-deploy-commands.log')
if log.is_file():
    text=log.read_bytes()[-32768:].decode('utf-8',errors='replace')
    report['traceback_frames']=[line.strip()[:220] for line in text.splitlines()
                                if line.strip().startswith('File ') or re.match(r'^[A-Za-z]+Error',line)][-5:]
print(json.dumps(report,sort_keys=True))
