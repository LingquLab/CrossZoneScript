"""Package saved aligned all-to-all results; no tests or device operations."""
import csv,hashlib,json,time,zipfile
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-urma-topology-validation-b2fe7de-host81-v1')
run=root/'alltoall-clock-full-1796660336588838095'
pilot=root/'alltoall-clock-pilot-1796660152565306377'
d=json.loads((run/'full.json').read_text());r=json.loads((run/'receipt.json').read_text())
assert d['status']=='PASS' and len(d['results'])==40 and r['status']=='PASS' and r['completed_cases']==40
assert r['revision']=='b2fe7deec81d70251ffc8eb660d8dc49df733c27'
export=root/('green-export-'+str(time.time_ns()));export.mkdir()
rows=d['results'];lookup={(x['mode'],x['transport'],x['bs']):x for x in rows}
with (export/'metrics-40-cases.csv').open('w',encoding='utf-8-sig',newline='') as f:
 writer=csv.writer(f);keys=list(rows[0]['cycle_metrics'])
 writer.writerow(['mode','cards','peers','transport','bs']+keys+['pair_error_bound_ns','actual_start_skew_ns'])
 for row in rows:
  n=int(row['mode'].rsplit('_',1)[1]);a=row['clock_alignment_ranks']
  assert len(a)==16 and all(not any(v['errors']) for v in a)
  for phase in ('first_validation_ranks','final_validation_ranks'):
   assert len(row[phase])==16 and all(v['mismatched_bytes']==0 and v['guard_mismatches']==0 for v in row[phase])
  writer.writerow([row['mode'],n,n-1,row['transport'],row['bs']]+[row['cycle_metrics'][k] for k in keys]+[max(v['evidence']['pair_error_bound_ns_max'] for v in a),max(v['evidence']['actual_core0_start_skew_ns_max'] for v in a)])
with (export/'mean-matrix.csv').open('w',encoding='utf-8-sig',newline='') as f:
 writer=csv.writer(f);writer.writerow(['cards','transport','BS32_us','BS64_us','BS128_us','BS256_us','BS512_us'])
 for n in (4,8,12,16):
  for t in ('urma','mte'):writer.writerow([n,t]+[lookup[f'alltoall_{n}',t,b]['cycle_metrics']['slowest_mean_us'] for b in (32,64,128,256,512)])
samples=0
with (export/'per-rank-samples.csv').open('w',encoding='utf-8-sig',newline='') as f:
 writer=csv.writer(f);writer.writerow(['mode','transport','bs','rank','iteration','active','start_cycles','hop1_done_cycles','end_cycles','duration_us'])
 for row in rows:
  for rank,records in enumerate(row['per_rank_raw_cycles']):
   assert len(records)==50
   for i,v in enumerate(records):
    writer.writerow([row['mode'],row['transport'],row['bs'],rank,i,v[3],*v[:3],row['per_rank_cycles_us'][rank][i] if v[3] else '']);samples+=1
files={str(p.name):p for p in export.iterdir()}
files.update({'REPORT.md':root/'scripts/urma-alltoall-report.md','raw/full.json':run/'full.json','raw/full-receipt.json':run/'receipt.json','raw/full.log':run/'full.log','raw/pilot.json':pilot/'pilot.json','raw/pilot-receipt.json':pilot/'receipt.json'})
def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for block in iter(lambda:f.read(1048576),b''):h.update(block)
 return h.hexdigest()
manifest=dict(revision=r['revision'],remote_run=str(run),cases=40,sample_rows=samples,alignment_protocol=d['alignment_protocol'],files=[dict(file=n,bytes=p.stat().st_size,sha256=digest(p)) for n,p in files.items()])
(export/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
files['manifest.json']=export/'manifest.json'
archive=export/'archive.zip'
with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for name,path in files.items():z.write(path,name)
print(json.dumps(dict(status='PACKAGED',archive=str(archive),sha256=digest(archive),bytes=archive.stat().st_size,cases=40,sample_rows=samples),separators=(',',':')))
