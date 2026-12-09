"""Summarize Gate0 cycle records and compare to the adjacent uninstrumented run."""
import csv,json,sys,types
from pathlib import Path
module=types.ModuleType('instrument_wave_p3_gate0');exec(INSTRUMENT,module.__dict__);sys.modules[module.__name__]=module
ns={};exec(ANALYZER,ns)
plain=Path(PLAIN);profile=Path(PROFILE);case='reduce8-mem-w32-o6'
s=json.loads((profile/'benchmark-receipt.json').read_text());p=json.loads((plain/'benchmark-receipt.json').read_text())
assert s['status']=='PASS' and p['status']=='PASS'
files=sorted((profile/'results'/case).glob('rank-*/bs-256-wave-p3-gate0-profile.json'));assert len(files)==16
raw=[json.loads(file.read_text()) for file in files];result=ns['summarize_profiles'](raw)
plain_us=p['results'][case]['slow_mean_us'];profile_us=s['results'][case]['slow_mean_us']
result.update(revision=REV,host='90.90.93.81',bs=256,case=case,plain_slow_mean_us=plain_us,instrumented_slow_mean_us=profile_us,instrumented_to_plain_ratio=profile_us/plain_us,baseline_reexecuted=False,historical_same_host_baseline_us=216.80554)
result['jettys']={key:dict(min=min(r[key] for r in raw),max=max(r[key] for r in raw)) for key in ['allocated_jettys','active_jettys']}
result['accounting']='Inclusive per-core medians. Child/parent and concurrent-core costs overlap. Issue intervals are not DMA/vector execution. Core-entry spans/envelopes use within-rank device counters. Ratio compares separate adjacent runs. End timestamps exclude the diagnostic record store, which official profiler duration includes.'
(profile/'stage-profile-summary.json').write_text(json.dumps(result,indent=2))
with (profile/'p3-bs256-stage-median-roles.csv').open('w',newline='') as f:
 writer=csv.writer(f);writer.writerow(['role',*result['columns']])
 for role,values in result['roles'].items():writer.writerow([role,*values])
columns=['duration','role','setup','cache_read','select_bank','acquire','send0','send1','quiet','aggregate','scan_s0','scan_s1','partial_join','summary_publish','incoming_poll','partial_poll','partial_compute_issue','final_compute_issue','send_enqueue','send_publish','output_drain','partial_marker','mem_partial_publish','credit_join','credit_publish','coordinator_drain','consumer_publish','coordinator_loop']
indices=[result['columns'].index(name) for name in columns]
report={k:result[k] for k in ['revision','host','bs','case','plain_slow_mean_us','instrumented_slow_mean_us','instrumented_to_plain_ratio','baseline_reexecuted','historical_same_host_baseline_us','jettys','accounting','median_max_core_duration_us','median_core_entry_span_us','median_core_clock_envelope_us']}
report.update(status='PASS',ranks=16,retained_epochs_per_rank=16,cores=56,columns=columns,roles={role:[round(values[i],3) for i in indices] for role,values in result['roles'].items()})
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
