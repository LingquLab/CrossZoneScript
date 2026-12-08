"""在主容器执行原始 pull_and_run 入口，并返回紧凑统计。"""
import json
from pathlib import Path
import shlex
import subprocess

root = Path(ROOT)
result = dict(status='failed', stage='controller_start', label=CONFIG['label'], timer=CONFIG['timer'])
host_log = root / ('.git/pr22-' + CONFIG['label'] + '-controller.log')
inner = r'''import datetime,json,os,shlex,socket,subprocess,time
from pathlib import Path
root=Path(ROOT)
assert subprocess.check_output(['git','-C',ROOT,'rev-parse','HEAD'],text=True).strip()==REVISION
assert not subprocess.check_output(['git','-C',ROOT,'status','--porcelain']).strip()
with socket.socket() as sock:
    sock.bind(('0.0.0.0',0))
    port=sock.getsockname()[1]
run_id=CONFIG['label']+'-'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
output=root/'.megamoe-runs/results'/run_id
output.mkdir(parents=True,exist_ok=False)
log=output/'controller.log'
command=['bash',str(root/'scripts/pull_and_run_megamoe_ep64.sh'),'--timer',str(CONFIG['timer']),'--measure-timer',
         '--hosts',*HOSTS,'--num-processes','8','--num-tokens',*map(str,CONFIG['tokens']),
         '--clock-align','1','--repo',ROOT,'--env-file',str(root/'.megamoe-runs/deployment/env.sh'),
         '--python','python3','--port',str(port),'--timeout',str(max(240,CONFIG['timeout']-90))]
report=dict(status='failed',run_id=run_id,container_output=str(output),container_log=str(log),command=command,
    revision=REVISION,timer=CONFIG['timer'],clock_align=1,world_size=64,tokens=CONFIG['tokens'],
    context=dict(hidden=5120,intermediate_hidden=2304,experts=384,topk=6,shared_experts=1,routing='balanced',
        low_latency=1,warmups=10,measured_iterations=30,clock_lead_us=200000,pmu_backend='fast',
        duration_scope='mega_moe_impl kernel; excludes clock calibration and lead wait',
        input_token_fp8_data_bytes=5120,input_scaling_bytes='not_collected',
        aiv_count='not_collected',ccu_payload='not_applicable',ccu_loop_ms_bank='not_applicable',
        active_peer_pair_direction_counts='not_collected',per_peer_bandwidth='not_collected'))
(output/'receipt.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
start=time.monotonic()
with log.open('wb') as handle:
    p=subprocess.run(['timeout','-k','25s',str(CONFIG['timeout'])+'s',*command],cwd=output,stdout=handle,stderr=handle,timeout=CONFIG['timeout']+40)
report.update(entry_exit_code=p.returncode,entry_elapsed_seconds=time.monotonic()-start)
outputs=list(output.glob('megamoe_ep64_timer*'))
if p.returncode==0:
    assert len(outputs)==1,'expected_one_verified_output_directory'
    actual=outputs[0]
    config=json.loads((actual/'config.json').read_text())
    assert config['timer']==CONFIG['timer'] and config['measure_timer'] and config['clock_align']==1
    cases=json.loads((actual/'kernel_distributions.json').read_text())
    assert [c['tokens_per_rank'] for c in cases]==CONFIG['tokens']
    assert all(c['ranks']==64 and c['samples_per_rank']==30 and c['timer']==CONFIG['timer'] for c in cases)
    report['cases']=[{k:c[k] for k in ('tokens_per_rank','ranks','samples_per_rank','timer','slowest_rank_us','rank_range_us','all_rank_duration_us')} for c in cases]
    report['verified_output']=str(actual)
    if CONFIG['timer']:
        traces=json.loads((actual/'timer_summary.json').read_text())
        assert len(traces)==64*len(CONFIG['tokens'])
        report['verified_trace_count']=len(traces)
    report['status']='passed'
else:
    report['failure_log_tail']=log.read_text(errors='replace')[-7500:]
report['source_clean_after']=not subprocess.check_output(['git','-C',ROOT,'status','--porcelain']).strip()
(output/'receipt.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print('PR22_BENCHMARK_JSON='+json.dumps(report),flush=True)
'''
try:
    program = '\n'.join(k + '=' + repr(v) for k, v in dict(ROOT=ROOT, HOSTS=HOSTS, REVISION=REVISION, CONFIG=CONFIG).items()) + '\n' + inner
    command = 'source ' + shlex.quote(ROOT + '/.megamoe-runs/deployment/env.sh') + ' && exec python3 -B -c ' + shlex.quote(program)
    with host_log.open('wb') as handle:
        p = subprocess.run(['docker', 'exec', CONTAINER, 'bash', '--noprofile', '--norc', '-c', command], stdout=handle, stderr=handle, timeout=CONFIG['timeout'] + 65)
    result['docker_exit_code'] = p.returncode
    lines = [line for line in host_log.read_text(errors='replace').splitlines() if line.startswith('PR22_BENCHMARK_JSON=')]
    if lines:
        result.update(json.loads(lines[-1].split('=', 1)[1]))
    if p.returncode:
        result.update(status='failed', reason='controller_process_failed')
except Exception as exc:
    result.update(error_type=type(exc).__name__, reason='read_saved_controller_log')
result['host_log'] = str(host_log)
print(json.dumps(result))
