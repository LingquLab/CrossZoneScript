"""用相同算法只读比对A1/B1逐rank哈希，并核查旧控制器摘要算法。"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from run_e192_full_window import BATCHES,CANDIDATE,FULL_SHA,READY_TASK


REMOTE=r'''
import hashlib,json
from pathlib import Path
def read(window):
 root=Path(window['control_dir'])
 assert root.parent==Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs')
 rows={};fingerprints={};cases=[]
 for node in range(4):
  result=json.loads((root/f'node{node}-result.json').read_text())
  assert result['status']=='PASS' and result['cleanup_confirmed'] is True and result['exit_code']==0
 for path in sorted(root.glob('node*/*/rank*_benchmark.json')):
  row=json.loads(path.read_text());bs=row['case']['tokens'];timer=row['timer'];rank=row['rank']
  assert row['candidate']==CANDIDATE and row['num_experts']==192 and row['experts_per_rank']==6 and row['world_size']==32
  assert row['case']['mode']=='full' and row['correctness']=='PASS' and row['clock_align']==1
  assert len(row['measurement']['samples'])==30
  key=(bs,timer,rank);assert key not in rows;rows[key]=row
  fingerprints[f'{bs}/{timer}/{rank}']=row['output_sha256']
 assert set(rows)=={(b,t,r) for b in BATCHES for t in (0,1) for r in range(32)}
 for bs in BATCHES:
  for timer in (0,1):
   selected=[rows[(bs,timer,r)] for r in range(32)]
   alignment=[a for row in selected for a in row['clock_alignment']]
   assert all(a['reference_cycle']>0 and a['release_cycle']>=a['reference_cycle'] and a['error_bound_cycles']>=0 for a in alignment)
   cases.append(dict(bs=bs,timer=timer,records=len(selected),missing_align_mode=sum('align_mode' not in r for r in selected),
    alignment_counts=sorted({len(r['clock_alignment']) for r in selected}),
    common_reference_cycles=all([a['reference_cycle'] for a in r['clock_alignment']]==[a['reference_cycle'] for a in selected[0]['clock_alignment']] for r in selected),
    control_backends=sorted({a['control_backend'] for a in alignment})))
 return rows,hashlib.sha256(json.dumps(fingerprints,sort_keys=True,separators=(',',':')).encode()).hexdigest(),cases
a,ad,ac=read(A1);b,bd,bc=read(B1)
mismatches=[dict(bs=k[0],timer=k[1],rank=k[2],native=a[k]['output_sha256'],tilexr=b[k]['output_sha256']) for k in a if a[k]['output_sha256']!=b[k]['output_sha256']]
percase=[dict(bs=bs,timer=t,matches=sum(a[(bs,t,r)]['output_sha256']==b[(bs,t,r)]['output_sha256'] for r in range(32)),
 native_t0_t1_match=sum(a[(bs,0,r)]['output_sha256']==a[(bs,1,r)]['output_sha256'] for r in range(32)),
 tilexr_t0_t1_match=sum(b[(bs,0,r)]['output_sha256']==b[(bs,1,r)]['output_sha256'] for r in range(32))) for bs in BATCHES for t in (0,1)]
print(json.dumps(dict(status='PASS',purpose='same-algorithm read-only fingerprint audit; no workload PASS',
 npu_workloads_started=False,original_samples_modified=False,native_digest=ad,tilexr_digest=bd,
 native_matches_verified_a1=ad==EXPECTED_A1,cross_backend_hashes_equal=ad==bd,mismatch_records=len(mismatches),
 mismatch_examples=mismatches[:3],per_case=percase,native_clock_evidence=ac,tilexr_clock_evidence=bc)),flush=True)
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；固定full-window/3 Native A1和/4 TileXR B1，仅读已有逐rank JSON，用同一canonical算法比对哈希、clock记录；核查控制器聚合算法源码，不初始化Torch/NPU、不改原样本。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    a=json.loads((runs/'pr3-pod2-e192-full-window-20261213/3/execution/e192-full-window-summary.json').read_text(encoding='utf-8'))
    b=json.loads((runs/'pr3-pod2-e192-full-window-20261213/4/execution/window/full-window-summary.json').read_text(encoding='utf-8'))
    assert (a['backend'],a['trial'],b['backend'],b['trial'])==('native','A1','tilexr','B1')
    assert a['status']==b['status']=='PASS' and a['candidate']==b['candidate']==CANDIDATE
    assert a['worker_sha256']==b['worker_sha256']==FULL_SHA
    code=(runs/READY_TASK/'corrected-assets/controller_full_e192.py').read_text(encoding='utf-8')
    assert hashlib.sha256(code.encode()).hexdigest()=='2df49b1b665ed7a41477a0a3bc23f3e269825a47e58a9bb2425c29db4aeb48ec'
    lines=code.splitlines();selected=set()
    for i,line in enumerate(lines):
        if any(x in line for x in ('output_hash','sha256','fingerprint')):selected.update(range(max(0,i-2),min(len(lines),i+3)))
    snippets=[dict(line=i+1,text=lines[i][:500]) for i in sorted(selected)][:35]
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    values=dict(A1=a,B1=b,CANDIDATE=CANDIDATE,BATCHES=BATCHES,EXPECTED_A1=a['output_hashes_sha256'])
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:
        report=ssh.run('7.248.102.65',remote_script(REMOTE,''.join(k+'='+repr(v)+'\n' for k,v in values.items())),'fingerprint-audit',timeout=120)
    assert report.get('status')=='PASS',report
    report.update(saved_controller_b1_digest=b['output_hashes_sha256'],controller_hash_source=snippets)
    (output/'e192-fingerprint-audit.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
