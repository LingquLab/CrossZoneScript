"""Read-only host/build and saved timing comparison; no device launch."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import hashlib,json,statistics,subprocess
from pathlib import Path
base=Path('/root/deepep-build-validation')
root=base/BUILDNAME
prep=json.loads((root/'prepare-receipt.json').read_text());cfg=json.loads((root/'config.json').read_text())
sdk=Path(prep['sdk']);metadata=json.loads((sdk/'deepep-sdk.json').read_text()).get('build',{})
result=dict(host=HOST,read_only=True,device_launch=False,cann=cfg['cann'],sdk_sha256=hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest(),sdk_build={k:metadata.get(k) for k in ['cann_version','target','rdma_backend','hns_1825_pi_on_chip']})
versions=[]
for p in [Path('/usr/local/Ascend/driver/version.info'),Path(cfg['cann'])/'version.info',Path(cfg['cann'])/'compiler/version.info']:
 if p.is_file():
  lines=[s.strip()[:100] for s in p.read_text(errors='replace').splitlines() if s.strip().lower().startswith(('version=','version:','version =','innerversion=','firmwareversion='))]
  versions.append(dict(file=str(p),version_fields=lines[:3]))
result['versions']=versions
q=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=30)
# Preserve full raw table on green; the preview carries no inferred field meanings.
out=base/('ep16-environment-snapshot-'+HOST.rsplit('.',1)[1]+'.txt');out.write_text(q.stdout)
result['npu_smi']=dict(exit_code=q.returncode,raw_preview=q.stdout[:650],raw_saved=str(out))
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':HOST,'ssh':'local'}]}),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
d=json.loads(q.stdout)['environments'][0];result['occupancy']=dict(status=d['status'],busy_or_unknown=[s['id'] for s in d['devices'] if s['state']!='idle'])
result['saved_cases']=[]
for relative in CASEPATHS:
 p=base/relative;files=list(p.glob('bs-*-rank-mean.json'));assert len(files)==1
 d=json.loads(files[0].read_text());samples=d['samples_by_rank'];means=[statistics.mean(row[-50:]) for row in samples];slow=max(range(len(means)),key=lambda i:means[i])
 row=dict(case=relative.split('/')[-1],slow_rank=slow,rank_mean_us=dict(min=round(min(means),3),median=round(statistics.median(means),3),max=round(max(means),3)),slow_first5_us=round(statistics.mean(samples[slow][:5]),3),slow_last5_us=round(statistics.mean(samples[slow][-5:]),3))
 budgets=list(p.glob('rank-*/combine-clock-deadline-budgets.json'))
 row['clock_budget_ns']=dict(ranks=len(budgets),max_total=max((json.loads(f.read_text())['max_total_ns'] for f in budgets),default=None))
 mf=list(p.glob('rank-*/combine-clock-models.json'))
 if mf:
  m=json.loads(mf[0].read_text());models=m['models']
  row['clock']=dict(windows=m['windows'],samples=m['samples'],gap_secs=m['gap_secs'],all_residual_validated=all(s['residual_validated'] for s in models),max_anchor_error_ns=max(s['anchor_error_cycles'] for s in models),max_rate_bound_ppm=round(max(s['alpha_error_bound_ppm'] for s in models),6))
 result['saved_cases'].append(row)
text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=3900
print(text)
'''
CASES={
'90.90.93.79':('ep16-wave-p2-build-e95287b-host79-v1',[
'ep16-wave-p2-first4-e95287b-host79-bs256-v1/results/reduce8-mem-w32-o6',
'ep16-wave-p1-auto-5137dd7-host79-bs256-v1/results/baseline']),
'90.90.93.81':('ep16-wave-p3-clockv2-build-b9eaad1-host81-v1',[
'ep16-wave-p2p3-clockv2-ab-host81-bs256-v2/p2/results/reduce8-mem-w32-o6',
'ep16-wave-p2p3-clockv2-ab-host81-bs256-v2/p3/results/reduce8-mem-w32-o6',
'ep16-baseline-clockv2-048f743-host81-bs256-v1/results/baseline'])}
def read(host):
 build,paths=CASES[host]
 code='HOST='+repr(host)+'\nBUILDNAME='+repr(build)+'\nCASEPATHS='+repr(paths)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE
 q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=120)
 Path('env-'+host+'.stdout.log').write_text(q.stdout);Path('env-'+host+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Environment comparison incomplete; inspect saved read-only logs'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,CASES))
text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows),separators=(',',':'))
if len(text.encode())>4096:
 for r in rows:r['npu_smi']['raw_preview']=r['npu_smi']['raw_preview'][:250]
 text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows),separators=(',',':'))
assert len(text.encode())<=4096
print(text)
