"""Read-only inventory of existing host81 profiling; never launches device work."""
import json
from pathlib import Path
import subprocess
from bench_clock_align_host81 import find_ssh, HOST

REMOTE = r'''
import csv,json
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-combine-stage2-c8fa5f5-host81-v1')
reports=[]
for p in sorted(root.glob('bench-clock-summary-*.json'))[-10:]:
    d=json.loads(p.read_text())
    reports.append({'id':p.stem.removeprefix('bench-clock-summary-'),'v1':[d.get('combine',{}).get('v1_bs'+str(b),{}).get('slow_mean') for b in (32,64,128)]})
runs=sorted(root.glob('bench-clock-combine-runs-*'))
assert runs, 'No saved profiler runs'
files=list((runs[-1]/'v1_bs128'/'rank_000').rglob('kernel_details.csv'))
assert files, 'No kernel_details.csv for latest v1_bs128 rank0'
with files[0].open(newline='',encoding='utf-8-sig') as f:
    reader=csv.DictReader(f); fields=reader.fieldnames; rows=[r for r in reader if 'combine_ep16_jit' in str(r.get('Name','')) or 'combine_ep16_jit' in str(r.get('Op Name',''))]
# Header names only; no bulk profiling records leave host.
interesting=[x for x in fields if any(k in x.lower() for k in ['name','duration','vec','mte','pipe','scalar','core','task','block','bandwidth'])]
out={'read_only':True,'device_launch':False,'runs':reports,'sample_run':runs[-1].name,'csv_count':len(files),'combine_rows':len(rows),'columns':interesting[:45], 'other_columns':len(fields)-len(interesting)}
s=json.dumps(out,ensure_ascii=True,separators=(',',':')); assert len(s.encode())<3100; print(s)
'''

def main():
    p = subprocess.run([*find_ssh(HOST), 'python3 -'], input=REMOTE, capture_output=True, text=True, timeout=120)
    Path('profile-inventory.saved-stdout.txt').write_text(p.stdout)
    Path('profile-inventory.saved-stderr.txt').write_text(p.stderr)
    assert p.returncode == 0, 'Read-only profiling inspection failed; inspect saved local evidence'
    result=json.loads(p.stdout)
    text=json.dumps(result,ensure_ascii=True,separators=(',',':'))
    assert len(text.encode())<3200
    print(text)

if __name__=='__main__':main()
