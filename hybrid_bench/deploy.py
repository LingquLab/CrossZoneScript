"""Distribute the three prepared packages; no NPU allocations or kernels."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

WORKER='"""Pinned MegaMoE benchmark worker; called only after the controller\'s idle gate."""\nimport argparse\nimport json\nimport os\nfrom pathlib import Path\nimport sys\n\n\ndef worker(local_rank, cfg):\n    source = Path(cfg[\'source\'])\n    os.chdir(source)\n    sys.path[:0] = [str(source), str(source / \'tests\')]\n    import csv\n    import math\n    import torch\n    import torch_npu\n    import torch.distributed as dist\n    import deep_gemm\n    from deep_gemm.testing import bench_msprof\n    from deep_gemm.testing.envs import init_dist\n    from deep_gemm.mega.clock_align import ClockAlign\n    from test_mega_moe import MegaMoECase, check_correctness, check_output, sync_before_forward\n\n    torch.set_num_threads(1)\n    rank, world, group = init_dist(local_rank, 8)\n    assert world == 64\n    assert Path(deep_gemm.__file__).resolve().parent == source / \'deep_gemm\'\n    out = Path(cfg[\'data\']) / cfg[\'label\']\n    out.mkdir(parents=True, exist_ok=True)\n    golden = Path(cfg[\'data\']) / \'golden-main\'\n    golden.mkdir(exist_ok=True)\n    record = dict(rank=rank, label=cfg[\'label\'], revision=cfg[\'revision\'], timer=0,\n                  source=str(source), package=deep_gemm.__file__, cases=[])\n    path = out / f\'rank{rank:04d}.json\'\n    case = MegaMoECase(group, 5120, 2304, 384, 6, 512,\n                      num_shared_experts=1, activation_clamp=7.0,\n                      with_baseline=False, routing=\'balanced\')\n    try:\n        # Compile before ranks enter the first collective kernel. This still owns NPU resources.\n        deep_gemm._C.set_dry_run(True)\n        try:\n            for bs in cfg[\'sizes\']:\n                case.create_inputs(bs)\n                case.run_fused(low_latency=True)\n        finally:\n            deep_gemm._C.set_dry_run(False)\n        dist.barrier(group)\n        align = ClockAlign(group, 200000)\n        for bs in cfg[\'sizes\']:\n            case.create_inputs(bs)\n            check_correctness(case, 2, low_latency=True)\n            differences = []\n            for seed in (1, 0):\n                case.create_inputs(bs, seed_offset=seed)\n                case.y.fill_(float(\'nan\'))\n                case.run_fused(low_latency=True)\n                actual = case.y.cpu()\n                assert torch.isfinite(actual).all().item(), \'nonfinite output\'\n                target = golden / f\'bs{bs}_rank{rank:04d}_seed{seed}.pt\'\n                if cfg[\'label\'] == \'main\':\n                    assert not target.exists(), \'golden output already exists; inspect previous run\'\n                    torch.save(actual, target)\n                else:\n                    reference = torch.load(target, map_location=\'cpu\', weights_only=True)\n                    check_output(actual, reference)\n                    a, b = actual.float(), reference.float()\n                    differences.append(float(((a-b).square().sum() / (a.square().sum()+b.square().sum()).clamp_min(1e-30)).item()))\n            # Seed 0 is restored by the last correctness forward; all groups time identical inputs.\n            clocks = []\n\n            def forward():\n                sync_before_forward(group)\n                with align.launch(f\'{cfg["label"]}/bs{bs}\') as (info, release):\n                    case.run_fused(low_latency=True, before_launch=release)\n                clocks.append(info)\n\n            samples = out / f\'bs{bs}\' / f\'rank{rank:04d}_msprof.csv\'\n            samples.parent.mkdir(exist_ok=True)\n            bench_msprof(forward, kernel_names=\'mega_moe_impl\', num_warmups=10,\n                         num_tests=30, backend=\'fast\', barrier_comm_profiling=True,\n                         sample_csv=samples)\n            with samples.open(newline=\'\') as stream:\n                rows = list(csv.DictReader(stream))\n            assert [int(row[\'iteration\']) for row in rows] == list(range(1, 31))\n            durations = [float(row[\'duration_us\']) for row in rows]\n            assert all(math.isfinite(x) and x > 0 for x in durations)\n            assert len(clocks) >= 30\n            record[\'cases\'].append(dict(bs=bs, correctness=True, repeats=4,\n                                        compared_to_main=cfg[\'label\'] != \'main\',\n                                        max_diff=max(differences, default=0),\n                                        samples_us=durations,\n                                        references=[x[\'reference_cycle\'] for x in clocks[-30:]]))\n            temp = path.with_suffix(\'.partial\')\n            temp.write_text(json.dumps(record))\n            temp.replace(path)\n            dist.barrier(group)\n    finally:\n        case.destroy()\n        dist.destroy_process_group()\n\n\ndef main():\n    parser = argparse.ArgumentParser()\n    parser.add_argument(\'config\')\n    cfg = json.loads(Path(parser.parse_args().config).read_text())\n    # Clear inherited experiment switches for main/parent/default; only ablation groups set them.\n    for name in (\'DG_SMALL_BS_HYBRID\', \'DG_SMALL_BS_CROSS_MEM_N19\'):\n        os.environ.pop(name, None)\n    os.environ.update(cfg.get(\'experiment_env\', {}))\n    import torch.multiprocessing\n    torch.multiprocessing.spawn(worker, args=(cfg,), nprocs=8)\n\n\nif __name__ == \'__main__\':\n    main()\n'

JUMP = r'''
import concurrent.futures,hashlib,json,pathlib,shlex,subprocess
BASE='/workspace/hybrid-e5b6781b-node'
HOSTS=['7.248.102.'+str(57+i) for i in range(8)]
PACKAGES=[('main','d488218ad678a81497a6422849d03894a1886b1c','caa814a04e6beb3ae752e0ee143ba6278cf5bad46593ae96fc31ce0ef8cf8685'),('parent','f53d8bb78fed6342c6140e6429ed0a716cc37f33','9c83d75e337647f265dc076df72722c57c2d702211eafd856f7ef079e6a385d4'),('candidate','fa9e97627875957c17720740470b12a8804819b6','75697a1e983bce8f8537ebee0ebb6f6981e1ef275fe3292350e60ca50fc06e2e')]
def ssh(i,command):return ['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+HOSTS[i],command]
cache=pathlib.Path('/tmp/hybrid-e5b6781b-packages');cache.mkdir(exist_ok=True)
archives={}
for label,sha,binary in PACKAGES:
 path=cache/(label+'.tgz')
 root=BASE+'0/'+label+'-'+sha[:7]
 with path.open('wb') as stream:
  p=subprocess.run(ssh(0,shlex.join(['docker','exec','deepep_test','tar','--dereference','-czf','-','-C',root,'src','revision.txt','python.txt'])),stdout=stream,stderr=subprocess.PIPE,timeout=90)
 assert p.returncode==0,'PACKAGE_CREATION_FAILED'
 archives[label]=(path,hashlib.sha256(path.read_bytes()).hexdigest())

CHECK=r"""
import hashlib,importlib,json,os,pathlib,subprocess,sys
rows=[]
root=pathlib.Path(BASE+str(INDEX));root.mkdir(exist_ok=True)
for label,sha,want in PACKAGES:
 p=root/(label+'-'+sha[:7])
 assert (p/'revision.txt').read_text().strip()==sha
 code='import hashlib,json,pathlib,deep_gemm; p=pathlib.Path(deep_gemm._C.__file__); print(json.dumps(dict(package=deep_gemm.__file__,sha256=hashlib.sha256(p.read_bytes()).hexdigest())))'
 q=subprocess.run([sys.executable,'-B','-c',code],cwd=p/'src',capture_output=True,text=True,timeout=40)
 assert q.returncode==0,'IMPORT_FAILED_'+label
 result=json.loads(q.stdout.strip().splitlines()[-1]);assert result['sha256']==want,'BINARY_HASH_MISMATCH'
 assert pathlib.Path(result['package']).parent==p/'src/deep_gemm','WRONG_SOURCE_IMPORT'
 rows.append({'label':label,'revision':sha,'binary_sha256':want})
v=os.statvfs(root)
assert v.f_bavail*v.f_frsize>512*1024**2,'LOW_CONTAINER_DISK_SPACE'
manifest={'node':INDEX,'root':str(root),'packages':rows,'free_bytes':v.f_bavail*v.f_frsize}
(root/'deploy.json').write_text(json.dumps(manifest))
print('DEPLOY_JSON='+json.dumps(manifest))
"""
def deploy(i):
 root=BASE+str(i)
 try:
  if i:
   for label,sha,binary in PACKAGES:
    path,digest=archives[label];target=root+'/'+label+'-'+sha[:7]
    shell='set -e; mkdir -p '+target+'; cd '+target+'; cat > deployment.tgz; echo '+shlex.quote(digest+'  deployment.tgz')+' | sha256sum -c - >/dev/null; tar xzf deployment.tgz; rm deployment.tgz'
    with path.open('rb') as stream:
     p=subprocess.run(ssh(i,shlex.join(['docker','exec','-i','deepep_test','bash','-lc',shell])),stdin=stream,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120)
    assert p.returncode==0,'PACKAGE_TRANSFER_FAILED_'+label
  setup='mkdir -p '+root+'; cat > '+root+'/worker.py'
  p=subprocess.run(ssh(i,shlex.join(['docker','exec','-i','deepep_test','bash','-lc',setup])),input=WORKER.encode(),capture_output=True,timeout=25)
  assert p.returncode==0,'WORKER_TRANSFER_FAILED'
  source='BASE='+repr(BASE)+'\nINDEX='+str(i)+'\nPACKAGES='+repr(PACKAGES)+'\n'+CHECK
  command=shlex.join(['docker','exec','-i','deepep_test','bash','-lc','source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1; export PYTHONDONTWRITEBYTECODE=1; python3 -'])
  p=subprocess.run(ssh(i,command),input=source,capture_output=True,text=True,timeout=150)
  assert p.returncode==0,'DEPLOY_IMPORT_OR_DISK_CHECK_FAILED'
  for line in p.stdout.splitlines():
   if line.startswith('DEPLOY_JSON='):return json.loads(line.split('=',1)[1])
  raise ValueError('DEPLOY_OUTPUT_MISSING')
 except Exception as e:return {'node':i,'error_type':type(e).__name__,'reason':str(e) if isinstance(e,AssertionError) else 'INSPECT_DEPLOY_LOGS'}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(deploy,range(8)))
print(json.dumps({'phase':'DEPLOY','npu_started':False,'ready':all('packages' in r for r in rows),'nodes':rows},separators=(',',':')))
'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    # WORKER is a literal inserted at publication time; no green-local source lookup.
    code='WORKER='+repr(WORKER)+'\n'+JUMP
    with tempfile.TemporaryFile() as stream:
        stream.write(code.encode());stream.seek(0)
        result=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=470))
    (Path.cwd()/'hybrid-deploy-report.json').write_text(json.dumps(result))
    print(json.dumps(result,separators=(',',':')))
    if not result['ready']:raise SystemExit(1)

if __name__=='__main__':main()
