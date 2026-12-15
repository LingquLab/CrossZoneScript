"""Compare sequential first-warp phases with parallel weight work; no clock-domain mixing."""
import contextlib,hashlib,io,json,math,runpy,statistics
from pathlib import Path
ROOT=Path.cwd();STATE=ROOT/'countmetaphase-alignedtimer02'
result=json.loads((STATE/'result.json').read_text());assert result['status']=='PASS'
REV='9c124044f70771a50bcc3ac1f5bc7464e34535dd';assert result['revision']==REV
captured=io.StringIO()
with contextlib.redirect_stdout(captured):runpy.run_path(str(Path(__file__).with_name('countmetaphase_download_r2.py')),run_name='__main__')
(STATE/'download.stdout').write_text(captured.getvalue(),encoding='utf-8')
download=json.loads((ROOT/'countmetaphase-alignedtimer02-download/result.json').read_text(encoding='utf-8'))
assert download['status']=='PASS' and download['all_sha256_verified'];DEST=Path(download['destination'])
manifest=json.loads((DEST/'phase-manifest.json').read_text(encoding='utf-8'));assert manifest['revision']==REV and len(manifest['files'])==192
names=['bank_ready','routes_ready','source_directory_done','count_send_done','weight_issue_done','count_reduce_done','ready_published','global_ready','vf_exit']
def describe(v):
 v=sorted(v);assert v;q=(len(v)-1)*.95;lo=math.floor(q);hi=math.ceil(q)
 return dict(count=len(v),mean=statistics.mean(v),median=statistics.median(v),min=v[0],max=v[-1],p95=v[lo]+(v[hi]-v[lo])*(q-lo))
rows=[];weights=[]
for file in manifest['files']:
 p=DEST/file['path'];body=p.read_bytes();assert hashlib.sha256(body).hexdigest()==file['sha256'];data=json.loads(body)
 assert data['revision']==REV and data['rank']==file['rank'] and data['sample']==file['sample'] and len(data['cores'])==32
 assert data['phase_names'][1:]==names
 for core in data['cores']:
  w=core['warp_phase_cycles'];assert len(w)==16 and all(len(x)==10 and all(b>=a for a,b in zip(x,x[1:])) for x in w)
  begin=min(x[0] for x in w);end=max(x[9] for x in w);span=end-begin;assert span>0
  row=dict(rank=data['rank'],sample=data['sample'],core=core['core'],count_owner=core['core']<6,system_metadata_us=core['system_metadata_cycles']/1000,vf_span_clock64=span,warp0_segments={name:w[0][i+1]-w[0][i] for i,name in enumerate(names)},warp0_segment_fractions={name:(w[0][i+1]-w[0][i])/span for i,name in enumerate(names)},latest_weight_issue_after_warp0_global_ready_clock64=max(x[5] for x in w[1:13])-w[0][8],vf_tail_after_warp0_global_ready_clock64=end-w[0][8])
  rows.append(row)
  weights.extend(dict(rank=data['rank'],sample=data['sample'],core=core['core'],warp=i,duration_clock64=w[i][5]-w[i][4]) for i in range(1,13))
assert len(rows)==6144 and len({(r['rank'],r['sample'],r['core']) for r in rows})==6144
report=dict(status='PASS',revision=REV,scope='Diagnostic branch with extra per-warp stores. Raw SIMT clock64 cycles are not converted to 1 GHz system-time microseconds; not a <20 us acceptance run.',ranks=64,rounds=3,metadata_envelopes=6144,system_metadata_us=describe([r['system_metadata_us'] for r in rows]),vf_span_clock64=describe([r['vf_span_clock64'] for r in rows]),active_weight_warp_issue_span_clock64=describe([r['duration_clock64'] for r in weights]),latest_weight_issue_after_warp0_global_ready_clock64=describe([r['latest_weight_issue_after_warp0_global_ready_clock64'] for r in rows]),vf_tail_after_warp0_global_ready_clock64=describe([r['vf_tail_after_warp0_global_ready_clock64'] for r in rows]),first_warp_phases={},download=download)
for label,owner in [('count_owner_cores_0_to_5',True),('other_cores',False)]:
 selected=[r for r in rows if r['count_owner']==owner]
 report['first_warp_phases'][label]={name:dict(raw_clock64_cycles=describe([r['warp0_segments'][name] for r in selected]),fraction_of_vf_span=describe([r['warp0_segment_fractions'][name] for r in selected])) for name in names}
(DEST/'phase-statistics.json').write_text(json.dumps(dict(report=report,per_core=rows,weight_warps=weights),ensure_ascii=False,indent=2),encoding='utf-8')
(STATE/'phase-statistics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=True))
