"""Archive existing .81 topology evidence on the user's green Windows D drive."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import time
import zipfile
from transport import find_ssh

assert os.name == 'nt', 'This archive targets the green Windows computer only'
base=Path('D:/work/UBX\u653b\u5173')
base.mkdir(parents=True,exist_ok=True)
dest=base/'2026-12-07-EP16-URMA-topology-0658a17'
if dest.exists():dest=base/('2026-12-07-EP16-URMA-topology-0658a17-'+str(time.time_ns()))
dest.mkdir()
raw=dest/'raw';raw.mkdir()
root='/root/deepep-build-validation/ubx-ep16-urma-topology-validation-0658a17-host81-v1'
full=root+'/urma-topology-full-1796653243003340429'
pilot=root+'/urma-topology-pilot-1796652959083418302'
sources={'full.json':full+'/full.json','full-receipt.json':full+'/receipt.json','full.log':full+'/full.log','pilot.json':pilot+'/pilot.json','pilot-receipt.json':pilot+'/receipt.json'}
pref=find_ssh('90.90.93.81')
for name,remote in sources.items():
    p=subprocess.run([*pref,'sha256sum '+remote],capture_output=True,timeout=30)
    assert p.returncode==0,'Remote checksum failed: '+name
    expected=p.stdout.decode('ascii').split()[0]
    p=subprocess.run([*pref,'cat '+remote],capture_output=True,timeout=120)
    assert p.returncode==0,'Evidence read failed: '+name
    assert hashlib.sha256(p.stdout).hexdigest()==expected,'Transfer checksum mismatch: '+name
    (raw/name).write_bytes(p.stdout)
d=json.loads((raw/'full.json').read_text(encoding='utf-8'))
r=json.loads((raw/'full-receipt.json').read_text(encoding='utf-8'))
assert d['status']=='PASS' and len(d['results'])==120
assert r['status']=='PASS' and r['revision']=='0658a176cbdb5367107cf06a70d8257bc8010d6b'
assert r['completed_cases']==120 and r['pre']['idle16'] and r['post']['idle16']
rows=d['results']
assert len({(x['mode'],x['transport'],x['bs']) for x in rows})==120
for row in rows:
    assert row['status']=='PASS' and row['qps_per_peer']==1
    assert len(row['ownership_ranks'])==16 and all(v['passed'] for v in row['ownership_ranks'])
    for phase in ['first_validation_ranks','final_validation_ranks']:
        assert len(row[phase])==16 and all(v['mismatched_bytes']==0 and v['guard_mismatches']==0 for v in row[phase])
metric_fields=list(rows[0]['cycle_metrics'])
with (dest/'metrics-120-cases.csv').open('w',encoding='utf-8-sig',newline='') as f:
    writer=csv.writer(f)
    writer.writerow(['mode','transport','bs','qps','num_chunks','timing_limit']+['cycle_'+k for k in metric_fields]+['event_'+k for k in metric_fields])
    for row in rows:
        writer.writerow([row['mode'],row['transport'],row['bs'],row['qps_per_peer'],row['num_chunks'],'host_barrier_launch_skew_not_device_aligned']+[row['cycle_metrics'][k] for k in metric_fields]+[row['event_metrics'][k] for k in metric_fields])
lookup={(x['mode'],x['transport'],x['bs']):x for x in rows}
with (dest/'mean-matrix.csv').open('w',encoding='utf-8-sig',newline='') as f:
    writer=csv.writer(f);writer.writerow(['mode','transport','BS32_us','BS64_us','BS128_us','BS256_us','BS512_us'])
    for mode in dict.fromkeys(x['mode'] for x in rows):
        for transport in ['urma','mte']:
            writer.writerow([mode,transport]+[lookup[mode,transport,bs]['cycle_metrics']['slowest_mean_us'] for bs in [32,64,128,256,512]])
sample_count=0
with (dest/'per-rank-samples.csv').open('w',encoding='utf-8-sig',newline='') as f:
    writer=csv.writer(f);writer.writerow(['mode','transport','bs','rank','iteration','active','start_cycles','hop1_done_cycles','end_cycles','cycle_duration_us','event_envelope_us'])
    for row in rows:
        for rank,records in enumerate(row['per_rank_raw_cycles']):
            active=row['per_rank_active'][rank]
            cycles=row['per_rank_cycles_us'][rank];events=row['per_rank_event_us'][rank]
            assert len(records)==50 and len(active)==50
            for index,record in enumerate(records):
                flag=active[index]
                writer.writerow([row['mode'],row['transport'],row['bs'],rank,index,flag,*record[:3],cycles[index] if flag else '',events[index] if flag else ''])
                sample_count+=1
report=(Path(__file__).parent/'urma-topology-report.md').read_text(encoding='utf-8')
report+='\n## 绿区归档文件\n\n本目录 `raw/full.json` 为完整原始数据，`raw/full-receipt.json` 为执行回执；其他 raw 文件保留 pilot 证据和本轮日志。CSV采用UTF-8 BOM，可用Excel打开。`metrics-120-cases.csv` 包含cycle与诊断Event指标；`mean-matrix.csv` 为均值宽表；`per-rank-samples.csv` 包含逐卡逐次周期。`manifest.json` 记录文件SHA256。\n'
(dest/'REPORT.md').write_text(report,encoding='utf-8-sig')
manifest={'revision':r['revision'],'host':'90.90.93.81','remote_run':full,'completed_cases':120,'sample_rows':sample_count,'timing_limit':'host_barrier_launch_skew_not_device_aligned','files':[]}
for path in sorted(dest.rglob('*')):
    if path.is_file():manifest['files'].append({'file':path.relative_to(dest).as_posix(),'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
(dest/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
archive=dest/'archive.zip'
with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
    for path in sorted(dest.rglob('*')):
        if path.is_file() and path!=archive:z.write(path,path.relative_to(dest).as_posix())
with zipfile.ZipFile(archive) as z:assert z.testzip() is None
for item in manifest['files']:
    assert hashlib.sha256((dest/item['file']).read_bytes()).hexdigest()==item['sha256']
print(json.dumps({'status':'SAVED_AND_VERIFIED','directory':str(dest),'cases':120,'sample_rows':sample_count,'file_count':len(manifest['files'])+2,'zip_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'device_launch':False,'test_reexecuted':False},ensure_ascii=True,separators=(',',':')))
