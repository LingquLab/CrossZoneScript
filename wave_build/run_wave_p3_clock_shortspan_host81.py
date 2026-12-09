"""One short-span P3 BS256 clock model experiment with unchanged admission rules."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
BUILD='/root/deepep-build-validation/ep16-wave-p3-build-f70dcf5-host81-v1'
ROOT='/root/deepep-build-validation/ep16-wave-p3-clockshort-f70dcf5-host81-bs256-v1'
REV=json.loads((HERE/'p3-source-overlay.json').read_text())['revision']
CASES=[dict(name=mode+'-'+fm+'-w'+str(wave)+'-o'+str(owners),mode=mode,fm=fm,wave_tokens=wave,clos_owners=owners)
       for mode,fm,wave,owners in [('reduce8','mem',32,6),('4x4','urma',32,6),('direct','urma',128,8),('direct','urma',256,8)]]
PREPARE=r'''
import hashlib,json,shutil
from pathlib import Path
build=Path(BUILD);root=Path(ROOT)
p=json.loads((build/'prepare-receipt.json').read_text())
assert p['status']=='PREPARED' and p['plan_abi']==4 and p['revision']==REV
old=Path('/root/deepep-build-validation/ep16-wave-p3-first4-f70dcf5-host81-bs256-v1')
s=json.loads((old/'benchmark-receipt.json').read_text())
assert s['status']=='FAIL' and s.get('active') is None and not s.get('results')
r=s['runs']['reduce8-mem-w32-o6'];assert r['status']=='EXITED' and r['exit_code']==1
assert any('Clock model' in x or 'Clock calibration' in x for x in r.get('first_errors',[])), 'Unrelated failure requires separate diagnosis'
long_root=Path('/root/deepep-build-validation/ep16-wave-p3-clockdiag-f70dcf5-host81-bs256-v1')
long_state=json.loads((long_root/'benchmark-receipt.json').read_text())
assert long_state['status']=='FAIL' and long_state.get('active') is None
assert not root.exists(),'Clock diagnostic root exists; inspect evidence without replay'
root.mkdir();tests=root/'harness/tests'
shutil.copytree(Path(p['harness']).parents[1],tests,ignore=shutil.ignore_patterns('__pycache__'))
entry=tests/'ubx/test_combine.py';text=entry.read_text()
needle='        setattr(args, key, clock_options.get_default(key))'
assert text.count(needle)==1
text=text.replace(needle,needle+'\n    args.clock_align_samples=128\n    args.clock_align_warmup_samples=16\n    args.clock_align_calibration_windows=5\n    args.clock_align_calibration_gap_secs=0.5')
budget_anchor='                     for i in range(args.iters)]\n        with torch.npu.stream(stream):'
assert text.count(budget_anchor)==1
budget_replacement='                     for i in range(args.iters)]\n        budgets=[reference.ll_clock_model.error_budget(model,d) for d in deadlines]\n        (Path(args.output)/f"rank-{rank}"/"combine-clock-deadline-budgets.json").write_text(json.dumps(dict(max_total_ns=max(b["total_ns"] for b in budgets),alpha_error_bound_ppm=model["alpha_error_bound_ppm"],budgets=budgets)))\n        with torch.npu.stream(stream):'
text=text.replace(budget_anchor,budget_replacement)
compile(text,str(entry),'exec');entry.write_text(text)
ref=tests/'elastic/test_ep_low_latency.py';text=ref.read_text();original_hash=hashlib.sha256(text.encode()).hexdigest()
needle='    rows = samples.cpu().tolist()\n    anchor = ll_clock_model.window_from_rows(rows, runtime.rank, window)'
assert text.count(needle)==1
text=text.replace(needle,"""    rows = samples.cpu().tolist()
    diagnostic = dict(rank=runtime.rank,window=window,generation=generation,rows=rows)
    (Path(args.output)/f"rank-{runtime.rank}"/f"{operation}-clock-window-{window}.json").write_text(json.dumps(diagnostic))
    anchor = ll_clock_model.window_from_rows(rows, runtime.rank, window)""")
needle='    validate_clock_models(models, world, "calibration", rank, replay_id)'
assert text.count(needle)==1
text=text.replace(needle,"""    diagnostic = dict(rank=rank,models=models,samples=args.clock_align_samples,
                      warmup=args.clock_align_warmup_samples,windows=count,gap_secs=gap)
    (Path(args.output)/f"rank-{rank}"/f"{operation}-clock-models.json").write_text(json.dumps(diagnostic))
"""+needle)
compile(text,str(ref),'exec');ref.write_text(text)
settings=dict(samples=128,warmup_samples=16,calibration_windows=5,calibration_gap_secs=.5,admission_rules='unchanged',residual_threshold='unchanged',valid_sample_fraction=.75)
cfg=json.loads((build/'config.json').read_text());cfg.update(root=str(root),bs=256)
(root/'config.json').write_text(json.dumps(cfg,indent=2))
p.update(root=str(root),bs=256,harness=str(entry),harness_variant='clock_evidence_samples128_windows5_gap0p5',reference_source_sha256=original_hash,diagnostic_reference_sha256=hashlib.sha256(text.encode()).hexdigest(),device_launch=False,runtime_reused_from=str(build),clock_settings=settings)
(root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))
'''
TAIL=r'''
import contextlib,io,json
from pathlib import Path
captured=io.StringIO()
with contextlib.redirect_stdout(captured):
 try:exec(compile(RUNNER,'p3-clock-diagnostic-runner','exec'))
 except SystemExit as exc:exit_code=exc.code
result=json.loads(captured.getvalue())
result['clock_settings']=dict(samples=128,warmup_samples=16,windows=5,gap_secs=.5,admission='unchanged')
phase=result.get('phase')
files=sorted((Path(ROOT)/'results'/str(phase)).glob('rank-*/combine-clock-models.json'))
if files:
 models=json.loads(files[0].read_text())['models']
 result['invalid_models']=[{k:m.get(k) for k in ('rank','residual_cycles','holdout_limit_cycles','alpha_error_bound_ppm','rate_resolved','rate_clamped','valid_samples','rejected_samples')} for m in models if not m.get('residual_validated') or not m.get('rate_resolved') or m.get('rate_clamped')][:3]
result['clock_report_files']=len(files)
result['deadline_budget_ns']={}
for case in CASES:
 reports=list((Path(ROOT)/'results'/case['name']).glob('rank-*/combine-clock-deadline-budgets.json'))
 if reports:result['deadline_budget_ns'][case['name']]=dict(ranks=len(reports),max_total_ns=max(json.loads(p.read_text())['max_total_ns'] for p in reports))
text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
print(text)
raise SystemExit(exit_code)
'''
code='BUILD='+repr(BUILD)+'\nROOT='+repr(ROOT)+'\nREV='+repr(REV)+'\nCASES='+repr(CASES)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\nRUNNER='+repr((HERE/'remote_run_wave_p3_bs256.py').read_text())+'\n'
code+=PREPARE+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+TAIL
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=4500)
Path('p3-clockshort.stdout.log').write_text(q.stdout);Path('p3-clockshort.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:
  d=json.loads(q.stdout);detail={k:d.get(k) for k in ('status','phase','completed','active','invalid_models','clock_report_files','deadline_budget_ns')}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_CLOCK_DIAGNOSTIC')
 raise AssertionError('P3 clock diagnostic stopped; preserve evidence without replay: '+json.dumps(detail))
d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==4 and d['bs']==256
print(q.stdout.strip())
