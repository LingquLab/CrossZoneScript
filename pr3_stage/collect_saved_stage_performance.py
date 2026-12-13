"""只读提取已验收32p阶段与phase样本，失败窗口不纳入性能。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import sys

from run_stage_capability_smokes import CANDIDATE,WORKER_SHA
from run_raw_phase_capability import WORKER_SHA as PHASE_WORKER_SHA,PLAN

ROOT='/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs/'
NATIVE={
    'full':'ep32-perf-full-urma6-A1-defa9492dd',
    'no-combine':'ep32-perf-no-combine-urma6-A1-0d82ab92eb',
    'no-dispatch':'ep32-perf-no-dispatch-urma6-A1-d46858392e',
    'no-dispatch-combine':'ep32-perf-no-dispatch-combine-urma6-A1-0019ec0f41',
    'dispatch':'ep32-perf-dispatch-urma6-A1-db8a6d3e7a',
    'combine':'ep32-perf-combine-urma6-A1-9287b3e50a',
    'dispatch-combine':'ep32-perf-dispatch-combine-urma6-A1-42347e42a1',
}
NATIVE_MTE={'dispatch':'ep32-perf-dispatch-mte-A1-3c9b4ef387',
    'no-combine':'ep32-perf-no-combine-mte-A1-293702aeb0'}


def verify_saved_identity(row,config,mode,transport):
    """旧摘要未保存transport时，必须由原窗口配置证明，不猜测默认值。"""
    assert row['status']=='PASS' and row['cleanup_confirmed'] and row['op_mode']==mode
    assert config['mode']==mode and config['transport']==transport and config['backend']=='tilexr'
    if 'transport' in row:assert row['transport']==config['transport']
    assert row['control_dir']==config['control'] and config['batches']==[1024]
    assert row['candidate']==config['candidate']==CANDIDATE
    assert row['worker_sha256']==config['worker_sha256']==WORKER_SHA
    assert config['dispatch_urma_write'] is True
    return config['transport']


REMOTE='''import json,math,types
from pathlib import Path
measure=types.ModuleType('stream_measurement')
exec(compile(MEASURE,'stream-measurement','exec'),measure.__dict__)
rows=[]
for window in WINDOWS:
 root=Path(window['control_dir']);assert root.parent==Path(ROOT)
 summary=json.loads((root/'summary.json').read_text())
 assert summary['status']=='PASS' and summary['world_size']==32 and summary['backend']=='tilexr'
 assert summary['candidate']==CANDIDATE and summary['worker_sha256']==window['worker_sha256']
 for node in range(4):
  n=json.loads((root/f'node{node}-result.json').read_text())
  assert n['status']=='PASS' and n['cleanup_confirmed'] and n['ranks_verified']==8 and n['cases_verified']==window['case_count']
  assert all(v=='idle' for v in n['occupancy_after'].values())
 for mode,bs in window['cases']:
  native_root=Path(ROOT)/(NATIVE_MTE[mode] if window['transport']=='mte' else NATIVE[mode])
  native=json.loads((native_root/'summary.json').read_text())
  assert native['status']=='PASS' and native['backend']=='native' and native['world_size']==32 and native['candidate']==CANDIDATE
  assert native['transport']==window['transport']
  for node in range(4):
   n=json.loads((native_root/f'node{node}-result.json').read_text())
   assert n['status']=='PASS' and n['cleanup_confirmed'] and n['ranks_verified']==8 and n['cases_verified']==12
  for timer in (0,1):
   records={}
   for rank in range(32):
    path=root/f'node{rank//8}'/(mode+'-bs'+str(bs).zfill(4)+'-t'+str(timer))/f'rank{rank:04d}_benchmark.json'
    r=json.loads(path.read_text());m=r['measurement']
    assert r['correctness']=='PASS' and r['candidate']==CANDIDATE and r['rank']==rank and r['world_size']==32
    assert r['clock_align'] and r['validation_control']=='tilexr-bootstrap' and not r['torch_process_group_initialized']
    assert r['dispatch_urma_write_requested'] and len(m['samples'])==30 and m['timer']==bool(timer)
    if window['phase_trace']:
     t=r['phase_trace'];assert r['dispatch_phase_requested'] and t['source']=='urma_device_phase'
     assert t['complete'] and t['dropped']==0 and t['stage_exclusion']=='PASS' and t['lanes']==96
    records[rank]=m
   measured=measure.summarize_rank_samples(records,32)['slowest_rank_us']
   reference=next(c['slowest_rank_us'] for c in native['cases'] if c['bs']==bs and c['timer']==timer)
   for stats in (measured,reference):
    assert stats['count']==30 and all(math.isfinite(stats[k]) and stats[k]>0 for k in ('min','p50','p95','max'))
    assert stats['min']<=stats['p50']<=stats['p95']<=stats['max']
   rows.append(dict(op_mode=mode,bs=bs,timer=timer,transport=window['transport'],phase_trace=window['phase_trace'],
    tilexr={k:round(measured[k],3) for k in ('min','p50','p95','max')},
    native={k:round(reference[k],3) for k in ('min','p50','p95','max')},
    tilexr_vs_native_percent=round((measured['p50']/reference['p50']-1)*100,2),
    control_dir=str(root),native_control_dir=str(native_root),measurement_count=30,cleanup_confirmed=True))
print(json.dumps(dict(status='PASS',cases=rows,cleanup_confirmed=True)),flush=True)
'''


def collect(output):
    runs=Path.cwd()/'runs'
    raw=json.loads((runs/'pr3-pod2-raw-urma-phase-capability-20261213/1/execution/raw-phase-capability-summary.json').read_text(encoding='utf-8'))
    assert raw['status']=='PASS' and raw['cleanup_confirmed'] and raw['full_native_mte_output_match']
    assert raw['candidate']==CANDIDATE and raw['worker_sha256']==PHASE_WORKER_SHA and len(raw['cases'])==14
    assert raw['transport']=='urma6'
    windows=[dict(control_dir=raw['control_dir'],worker_sha256=PHASE_WORKER_SHA,case_count=14,
        cases=[(p['mode'],128) for p in PLAN],transport='urma6',phase_trace=True,
        source_task='pr3-pod2-raw-urma-phase-capability-20261213/1')]
    for iteration,mode,transport in ((1,'dispatch','mte'),(2,'no-combine','mte'),(4,'dispatch-combine','urma6')):
        execution=runs/f'pr3-pod2-sized-dispatch-stage-isolation-20261213/{iteration}/execution'
        row=json.loads((execution/'sized-stage-summary.json').read_text(encoding='utf-8'))
        config=json.loads((execution/mode/'active-window.json').read_text(encoding='utf-8'))
        verified_transport=verify_saved_identity(row,config,mode,transport)
        windows.append(dict(control_dir=row['control_dir'],worker_sha256=WORKER_SHA,case_count=2,
            cases=[(mode,1024)],transport=verified_transport,phase_trace=False,
            transport_evidence=f'{mode}/active-window.json',
            source_task=f'pr3-pod2-sized-dispatch-stage-isolation-20261213/{iteration}'))
    source=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()=='62035c2f41045a00e7d3bf7b7ac16928306feb71bc475560cba41ee51ac1e847'
    payload=next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    snapshot=runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64';sys.path.insert(0,str(snapshot))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    prelude='ROOT='+repr(ROOT)+'\nNATIVE='+repr(NATIVE)+'\nNATIVE_MTE='+repr(NATIVE_MTE)+'\nCANDIDATE='+repr(CANDIDATE)+'\nWINDOWS='+repr(windows)+'\nMEASURE='+repr(payload['measure'])+'\n'
    with DirectSSH(output/'saved-performance-logs',HELPER) as ssh:
        result=ssh.run('7.248.102.65',remote_script(REMOTE,prelude),'saved-stage-performance',timeout=80)
    assert result.get('status')=='PASS' and result['cleanup_confirmed'] and len(result['cases'])==20,result
    report=dict(status='PASS',read_only=True,npu_workloads_started=False,world_size=32,clock=1,
        align_mode='at-first',lead_us=200000,warmups=10,iterations_per_side_per_case=30,
        candidate=CANDIDATE,windows=windows,cases=result['cases'],cleanup_confirmed=True,
        statistics='同轮32rank最慢耗时的Min/P50/P95/Max',unit='us',formal_abba_completed=False,
        configuration=dict(hidden=5120,intermediate_hidden=2304,experts=384,topk=6,shared_experts=1,
            clamp=10,low_latency=1,routing='balanced',output='BF16',allocation_capacity=1024,
            input_bytes_per_token=5280,routing_metadata_bytes_per_token=72,combine_bytes_per_route=10240,
            configured_aic=32,configured_aiv=64,actual_active_lanes='未采集',
            dispatch_payload='包含map/header/padding，实际发送字节未采集，不能用input代替',
            ccu_payload_loop_ms_bank='不适用',per_peer_bandwidth='未采集',
            topology='32rank；逻辑上限31peer/rank、496无向对/992方向，跨机24peer/384对/768方向；逐轮实际激活peer/卡对与瞬时双向并发未采集',
            stage_boundary='被裁阶段不在被测区间执行；full准备、JIT、clock校准和校验在event外'),
        limitation='原生为已有MTE Dispatch阶段窗口，不是URMA Dispatch同算法配对；MTE准备策略的隔离记录与六口profile分开，不拼成ABBA；phase为独立捕获')
    (output/'saved-stage-performance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='Bridge显式JSON，必须为空对象；只读已通过窗口，不启动NPU')
    args=parser.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    print(json.dumps(collect(args.args_file.resolve().parent)),flush=True)


if __name__=='__main__':main()
