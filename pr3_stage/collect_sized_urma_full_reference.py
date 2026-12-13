"""只读采集已验收32p URMA Dispatch full窗口，与原生相同Combine策略作性能参考。"""
import argparse
import json
from pathlib import Path
import sys

CANDIDATE='718e93f0fdfb5ff2d759bb2463849f94593a6a0a'
SDK='11e3d086e1bafee2fa230ad4f28f89c706527b65'
NATIVE={
    'urma6':'/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs/ep32-perf-full-urma6-A1-defa9492dd',
    'urma6p2':'/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs/ep32-perf-full-urma6p2-A1-ab14401763',
}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式JSON：transport默认urma6，可选urma6p2；只读，不启动NPU')
    args=parser.parse_args();transport=json.loads(args.args_file.read_text(encoding='utf-8')).get('transport','urma6')
    assert transport in NATIVE
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs';windows=[]
    for iteration in ((1,2) if transport=='urma6' else (4,)):
        root=runs/f'pr3-pod2-sized-urma-full-probe-20261213/{iteration}/execution'
        row=json.loads((root/'sized-urma-full-summary.json').read_text(encoding='utf-8'))
        assert row['status']=='PASS' and row['cleanup_confirmed'] and row['native_mte_output_sha256_match']
        assert row['candidate']==CANDIDATE and row['sdk_commit']==SDK and row['transport']==transport
        windows.append(dict(control_dir=row['control_dir'],batches=row.get('batches',[row.get('bs')]),source_task=f'pr3-pod2-sized-urma-full-probe-20261213/{iteration}'))
    assert sorted(bs for w in windows for bs in w['batches'])==[32,64,128,256,512,1024]
    snapshot=runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64';sys.path.insert(0,str(snapshot))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    remote='''import json,math
from pathlib import Path
def load(folder,backend,batches):
 root=Path(folder);assert root.parent==Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs')
 r=json.loads((root/'summary.json').read_text())
 assert r['status']=='PASS' and r['backend']==backend and r['transport']==TRANSPORT and r['candidate']==CANDIDATE and r['world_size']==32
 assert r['clock']==1 and r['align_mode']=='at-first' and r['lead_us']==200000 and r['warmups']==10 and r['iterations']==30
 assert {(c['bs'],c['timer']) for c in r['cases']}=={(bs,t) for bs in batches for t in (0,1)}
 for node in range(4):
  n=json.loads((root/f'node{node}-result.json').read_text());assert n['status']=='PASS' and n['cleanup_confirmed'] and n['cases_verified']==len(batches)*2 and n['ranks_verified']==8
  assert all(v=='idle' for v in n['occupancy_after'].values())
 for c in r['cases']:
  s=c['slowest_rank_us'];assert s['count']==30 and all(math.isfinite(s[k]) and s[k]>0 for k in ('p50','p95','max'))
  assert s['p50']<=s['p95']<=s['max']
 return r
native=load(NATIVE,'native',[32,64,128,256,512,1024]);tilexr={}
for w in WINDOWS:
 r=load(w['control_dir'],'tilexr',w['batches'])
 assert r['worker_sha256']=='bd90ee2726ef89a03720dd96750786df8573554ef2c034ec2ac526bca3606ac4'
 for c in r['cases']:tilexr[(c['bs'],c['timer'])]=c
rows=[]
for bs in (32,64,128,256,512,1024):
 ns=[next(c['slowest_rank_us'] for c in native['cases'] if c['bs']==bs and c['timer']==t) for t in (0,1)]
 ts=[tilexr[(bs,t)]['slowest_rank_us'] for t in (0,1)]
 values=[x['p50'] for x in ns+ts];delta=[(ts[t]['p50']/ns[t]['p50']-1)*100 for t in (0,1)]
 p95=[x['p95'] for x in ns+ts];maxima=[x['max'] for x in ns+ts]
 rows.append(str(bs)+' '+' '.join(format(v,'.3f') for v in values)+' '+' '.join(format(v,'.2f') for v in delta)+' '+' '.join(format(v,'.3f') for v in p95+maxima))
print(json.dumps(dict(display_rows=rows,native_worker_sha256=native['worker_sha256'],wheel_sha256=native['wheel_sha256'],windows_verified=len(WINDOWS)+1,cleanup_confirmed=True)),flush=True)
'''
    prelude='TRANSPORT='+repr(transport)+'\nCANDIDATE='+repr(CANDIDATE)+'\nNATIVE='+repr(NATIVE[transport])+'\nWINDOWS='+repr(windows)+'\n'
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:result=ssh.run('7.248.102.65',remote_script(remote,prelude),'collect-validated-full-reference',timeout=60)
    assert len(result.get('display_rows',[]))==6 and result.get('cleanup_confirmed'),result
    report=dict(status='PASS',purpose='read-only different-Dispatch-algorithm performance reference',world_size=32,
        transport=transport,candidate=CANDIDATE,tilexr_sdk_commit=SDK,windows=windows,native_control_dir=NATIVE[transport],
        native_entry='existing full API: MTE Dispatch plus native URMA Combine',tilexr_entry='URMA Dispatch plus TileXR URMA Combine',
        native_output_correctness_reference='Native MTE/MTE fingerprints checked in workload tasks; performance baseline uses matching Combine ports',
        statistics='P50/P95/Max of the slowest of 32 ranks in each round',unit='us',warmups=10,iterations_per_side_per_case=30,
        clock=1,align_mode='at-first',lead_us=200000,formal_abba_completed=False,root_cause_closed=False,
        npu_workloads_started=False,read_only=True,
        limitation='Different Dispatch algorithms and backend/SDK implementations; separate windows, no same-algorithm speedup or single-variable attribution',
        row_columns=['bs','native_p50_t0','native_p50_t1','tilexr_p50_t0','tilexr_p50_t1','delta_percent_t0','delta_percent_t1','native_p95_t0','native_p95_t1','tilexr_p95_t0','tilexr_p95_t1','native_max_t0','native_max_t1','tilexr_max_t0','tilexr_max_t1'],
        duration_decimal_places=3,percent_decimal_places=2,
        **{k:result[k] for k in ('display_rows','native_worker_sha256','wheel_sha256','windows_verified','cleanup_confirmed')})
    (output/'full-performance-reference.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
