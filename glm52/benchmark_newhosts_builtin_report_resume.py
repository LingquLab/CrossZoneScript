"""Complete the provided parser's saved-case layout and rerun offline reporting."""
import hashlib,json,os,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path('C:/Users/l00654177/Desktop/拓扑信息/benchmark_opt_builtin_report_16p_768mib_7kib_1')
PROJECT=Path('C:/Users/l00654177/AppData/Roaming/WeLink_Desktop/appdata/IM/l00654177/DownloadFiles/benchmark_opt/UB_MicroBenchmark-v2-arbitrary-grain-20260916')
STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
case_dir=ROOT/'profiling_floor_16p_7kib';output=case_dir/'output'
failed=json.loads((ROOT/'summary.json').read_text(encoding='utf-8'))
assert len(failed)==1 and failed[0]['failure_diagnostics']['primary_code']=='ORGANIZE_ERROR'
assert 'output' in failed[0]['failure_diagnostics']['primary_summary'] and 'case.json' in failed[0]['failure_diagnostics']['primary_summary']
provenance=json.loads((ROOT/'source-provenance.json').read_text(encoding='utf-8'))
assert provenance['kernel_launch'] is False and len(provenance['ranks'])==16
for row in provenance['ranks']:
 assert row['native_exit']==0 and row['correctness_validated'] and row['validation_rounds']==1
 assert hashlib.sha256((output/('rank'+str(row['rank'])+'.log')).read_bytes()).hexdigest()==row['combined_log_sha256']
for name,digest in provenance['source_tools_sha256'].items():assert hashlib.sha256((PROJECT/name).read_bytes()).hexdigest()==digest
case=json.loads((case_dir/'case.json').read_text(encoding='utf-8'))
assert len(case['ranks'])==16 and case['warmup_iterations']==5 and case['measured_iterations']==1
assert not (output/'case.json').exists()
archive=ROOT/'failed-import-1';archive.mkdir(exist_ok=False)
for name in ('summary.json','bandwidth_summary.csv','organize.stdout','organize.stderr'):
 path=ROOT/name
 if path.exists():path.rename(archive/name)
(output/'case.json').write_bytes((case_dir/'case.json').read_bytes())
env=dict(os.environ);env['PYTHONDONTWRITEBYTECODE']='1';env['PYTHONIOENCODING']='utf-8'
with (ROOT/'organize.stdout').open('wb') as out,(ROOT/'organize.stderr').open('wb') as err:
 process=subprocess.run([sys.executable,str(PROJECT/'test_case/tilexr/organizeResult.py'),str(ROOT),'--reparse'],cwd=PROJECT,env=env,stdout=out,stderr=err,timeout=150)
state={'status':'FAIL','kernel_launch':False,'operation':'provided offline result tools; saved output/case.json supplied','report_root':str(ROOT),'organize_exit':process.returncode,'prior_failure_preserved':str(archive)}
(STATE/'builtin-report-2-controller.json').write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8')
assert process.returncode==0,'Provided result parsing failed; inspect saved output without rerunning hardware'
result_path=output/'result.json';result=json.loads(result_path.read_text(encoding='utf-8'))
assert result['passed'] and result['jetty_timing_complete'] and len(result['jetty_timings'])==208
assert len(result['round_results'])==1 and result['round_results'][0]['passed']
files=[]
for path in sorted(ROOT.rglob('*')):
 if archive in path.parents:continue
 if path.is_file() and path.suffix.lower() in ('.html','.svg','.csv','.json'):files.append({'path':path.relative_to(ROOT).as_posix(),'bytes':path.stat().st_size})
assert any(row['path'] == 'visualization.html' for row in files)
assert result['jetty_visualization']['ok'] and Path(result['jetty_visualization']['html_file']).is_file()
assert any(row['path'].endswith('bandwidth_summary.csv') for row in files)
for name,digest in provenance['source_tools_sha256'].items():assert hashlib.sha256((PROJECT/name).read_bytes()).hexdigest()==digest
state.update(status='PASS',result_path=str(result_path),passed=True,jetty_samples=208,rounds=1,metrics={key:result[key] for key in ('single_rank_GBps','aggregate_GBps','measured_rounds','rank_send_bytes','active_rank_send_bytes') if key in result},generated_files=files,provided_tools_unchanged=True)
(STATE/'builtin-report-2-controller.json').write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8')
text=json.dumps(state,ensure_ascii=False);assert len(text.encode())<18000;print(text)
