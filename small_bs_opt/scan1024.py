"""Recover owned processes, add BS1024 references, then scan six sizes per pending group."""
import argparse,hashlib,importlib.util,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

WORKER='"""Pinned MegaMoE benchmark worker; called only after the controller\'s idle gate."""\nimport argparse\nimport json\nimport os\nfrom pathlib import Path\nimport sys\n\n\ndef worker(local_rank, cfg):\n    source = Path(cfg[\'source\'])\n    os.chdir(source)\n    sys.path[:0] = [str(source), str(source / \'tests\')]\n    import csv\n    import math\n    import torch\n    import torch_npu\n    import torch.distributed as dist\n    import deep_gemm\n    from deep_gemm.testing import bench_msprof\n    from deep_gemm.testing.envs import init_dist\n    from deep_gemm.mega.clock_align import ClockAlign\n    from test_mega_moe import MegaMoECase, check_correctness, check_output, sync_before_forward\n\n    torch.set_num_threads(1)\n    rank, world, group = init_dist(local_rank, 8)\n    assert world == 64\n    assert Path(deep_gemm.__file__).resolve().parent == source / \'deep_gemm\'\n    out = Path(cfg[\'data\']) / cfg[\'label\']\n    out.mkdir(parents=True, exist_ok=True)\n    golden = Path(cfg[\'data\']) / \'golden-main\'\n    golden.mkdir(exist_ok=True)\n    record = dict(rank=rank, label=cfg[\'label\'], revision=cfg[\'revision\'], timer=0,\n                  source=str(source), package=deep_gemm.__file__, cases=[])\n    path = out / f\'rank{rank:04d}.json\'\n    make_reference = cfg.get(\'create_reference\', cfg[\'label\'] == \'main\')\n    case_capacity = 1024 if min(cfg[\'sizes\']) > 512 else 512\n    case = MegaMoECase(group, 5120, 2304, 384, 6, case_capacity,\n                      num_shared_experts=1, activation_clamp=7.0,\n                      with_baseline=False, routing=\'balanced\')\n    try:\n        # Compile before ranks enter the first collective kernel. This still owns NPU resources.\n        deep_gemm._C.set_dry_run(True)\n        try:\n            for bs in cfg[\'sizes\']:\n                if bs > case_capacity:\n                    continue\n                case.create_inputs(bs)\n                case.run_fused(low_latency=True)\n        finally:\n            deep_gemm._C.set_dry_run(False)\n        dist.barrier(group)\n        align = ClockAlign(group, 200000)\n        for bs in cfg[\'sizes\']:\n            if bs > case_capacity:\n                case.destroy()\n                case = None\n                torch.npu.empty_cache()\n                case_capacity = 1024\n                case = MegaMoECase(group, 5120, 2304, 384, 6, case_capacity,\n                                  num_shared_experts=1, activation_clamp=7.0,\n                                  with_baseline=False, routing=\'balanced\')\n                case.create_inputs(bs)\n                deep_gemm._C.set_dry_run(True)\n                try:\n                    case.run_fused(low_latency=True)\n                finally:\n                    deep_gemm._C.set_dry_run(False)\n                dist.barrier(group)\n            case.create_inputs(bs)\n            check_correctness(case, 2, low_latency=True)\n            differences = []\n            for seed in (1, 0):\n                case.create_inputs(bs, seed_offset=seed)\n                case.y.fill_(float(\'nan\'))\n                case.run_fused(low_latency=True)\n                actual = case.y.cpu()\n                assert torch.isfinite(actual).all().item(), \'nonfinite output\'\n                target = golden / f\'bs{bs}_rank{rank:04d}_seed{seed}.pt\'\n                if make_reference:\n                    assert not target.exists(), \'golden output already exists; inspect previous run\'\n                    torch.save(actual, target)\n                else:\n                    reference = torch.load(target, map_location=\'cpu\', weights_only=True)\n                    check_output(actual, reference)\n                    a, b = actual.float(), reference.float()\n                    differences.append(float(((a-b).square().sum() / (a.square().sum()+b.square().sum()).clamp_min(1e-30)).item()))\n            # Seed 0 is restored by the last correctness forward; all groups time identical inputs.\n            clocks = []\n\n            def forward():\n                sync_before_forward(group)\n                with align.launch(f\'{cfg["label"]}/bs{bs}\') as (info, release):\n                    case.run_fused(low_latency=True, before_launch=release)\n                clocks.append(info)\n\n            samples = out / f\'bs{bs}\' / f\'rank{rank:04d}_msprof.csv\'\n            samples.parent.mkdir(exist_ok=True)\n            bench_msprof(forward, kernel_names=\'mega_moe_impl\', num_warmups=10,\n                         num_tests=30, backend=\'fast\', barrier_comm_profiling=True,\n                         sample_csv=samples)\n            with samples.open(newline=\'\') as stream:\n                rows = list(csv.DictReader(stream))\n            assert [int(row[\'iteration\']) for row in rows] == list(range(1, 31))\n            durations = [float(row[\'duration_us\']) for row in rows]\n            assert all(math.isfinite(x) and x > 0 for x in durations)\n            assert len(clocks) >= 30\n            record[\'cases\'].append(dict(bs=bs, correctness=True, repeats=4,\n                                        compared_to_main=not make_reference, capacity=case_capacity,\n                                        max_diff=max(differences, default=0),\n                                        samples_us=durations,\n                                        references=[x[\'reference_cycle\'] for x in clocks[-30:]]))\n            temp = path.with_suffix(\'.partial\')\n            temp.write_text(json.dumps(record))\n            temp.replace(path)\n            dist.barrier(group)\n    finally:\n        if case is not None:\n            case.destroy()\n        dist.destroy_process_group()\n\n\ndef main():\n    parser = argparse.ArgumentParser()\n    parser.add_argument(\'config\')\n    cfg = json.loads(Path(parser.parse_args().config).read_text())\n    # Clear inherited experiment switches for main/parent/default; only ablation groups set them.\n    for name in (\'DG_SMALL_BS_HYBRID\', \'DG_SMALL_BS_CROSS_MEM_N19\', \'DG_LL_PULL_STAGES\', \'DG_PRE_REDUCE_BEFORE_SHARED\', \'DG_SMALL_BS_SPEC_MAX_TOKENS\', \'DG_INPLACE_HYBRID_CROSS_MEM_N19\'):\n        os.environ.pop(name, None)\n    os.environ.update(cfg.get(\'experiment_env\', {}))\n    import torch.multiprocessing\n    torch.multiprocessing.spawn(worker, args=(cfg,), nprocs=8)\n\n\nif __name__ == \'__main__\':\n    main()\n'

DEPLOY=r'''
import concurrent.futures,json,shlex,subprocess
def node(i):
 root=('/dev/shm/' if i==1 else '/workspace/')+'small-bs-opt-e5b6781b-node'+str(i)
 code="import hashlib,pathlib,json\np=pathlib.Path("+repr(root+'/worker1024.py')+");p.write_text("+repr(WORKER)+");print(json.dumps({'node':"+str(i)+",'worker_sha256':hashlib.sha256(p.read_bytes()).hexdigest()}))\n"
 command=shlex.join(['docker','exec','-i','deepep_test','python3','-'])
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+i),command],input=code,text=True,capture_output=True,timeout=25)
  return json.loads(p.stdout) if p.returncode==0 else {'node':i,'rc':p.returncode}
 except Exception as e:return {'node':i,'error_type':type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(node,range(8)))
print(json.dumps({'nodes':rows}))
'''

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 return module

def invoke(connection,code,timeout):
 with tempfile.TemporaryFile() as stream:
  stream.write(code.encode());stream.seek(0)
  return json.loads(run_jump(connection,'python3 -',input_file=stream,timeout=timeout))

def configure():
 resume=load('six_sizes_resume',Path(__file__).with_name('continue.py'))
 runner=resume.configured_runner()
 runner.MATRIX[5]=[('main_1024','main',runner.MAIN,{}),('pull4_1024','pull4',runner.PULL4,{}),('opt_default_1024','candidate',runner.OPT,{})]
 runner.MATRIX[2]=[('opt_no_inplace_retry1','candidate',runner.OPT,{'DG_INPLACE_HYBRID_CROSS_MEM_N19':'0'}),('opt_no_pre','candidate',runner.OPT,{'DG_PRE_REDUCE_BEFORE_SHARED':'0'})]
 runner.MATRIX[3]=[('main_anchor','main',runner.MAIN,{})]
 runner.MATRIX[4]=[('opt_pull8','candidate',runner.OPT,{'DG_LL_PULL_STAGES':'8'})]
 supervisor=runner.engine.SUPERVISOR
 assert supervisor.count("str(root/'worker.py')")==1
 runner.engine.SUPERVISOR=supervisor.replace("str(root/'worker.py')","str(root/'worker1024.py')")
 original=runner.jump_source
 def jump():
  source=original()
  needle='  for number,(label,kind,sha,experiment) in enumerate(matrix[BATCH]):'
  assert source.count(needle)==1
  source=source.replace(needle,needle+"\n   current_sizes=[1024] if BATCH==5 else [32,64,128,256,512,1024]")
  needle="'sizes':[32,64,128,256,512],"
  assert source.count(needle)==1
  source=source.replace(needle,"'sizes':current_sizes,'create_reference':label in ('main','main_1024'),")
  needle='for j,bs in enumerate([32,64,128,256,512]):'
  assert source.count(needle)==1
  source=source.replace(needle,'for j,bs in enumerate(current_sizes):')
  source=source.replace("'bs':bs,'ranks':64", "'bs':bs,'capacity':1024 if bs>512 else 512,'ranks':64")
  compile(source,'six-size-jump','exec')
  return source
 runner.jump_source=jump
 return runner

def recover(connection):
 recovery=load('six_sizes_strict_recovery',Path(__file__).resolve().parents[1]/'hybrid_bench/recover_processes.py')
 old="root='/workspace/hybrid-e5b6781b-node'+str(INDEX)"
 assert recovery.HOST.count(old)==1
 host=recovery.HOST.replace(old,"root=('/dev/shm/' if INDEX==1 else '/workspace/')+'small-bs-opt-e5b6781b-node'+str(INDEX)")
 needle="row={'npu_reported_pid':pid,'host_proc_exists':p.exists()}"
 assert host.count(needle)==1
 detail="""
 try:
  row['comm']=(p/'comm').read_text().strip()[:64]
  row['cwd']=str((p/'cwd').resolve())[:180]
  status=(p/'status').read_text()
  row['parent_pid']=next((int(line.split()[1]) for line in status.splitlines() if line.startswith('PPid:')),None)
  row['namespace_pids']=next(([int(x) for x in line.split()[1:]] for line in status.splitlines() if line.startswith('NSpid:')),[])
 except (OSError,ValueError):pass
"""
 host=host.replace(needle,needle+'\n'+detail.rstrip())
 code="RUN='small-bs-opt-e5b6781b-20261214-2'\nCONTAINER="+repr(recovery.CONTAINER)+'\nHOST='+repr(host)+'\n'+recovery.JUMP
 result=invoke(connection,code,75)
 (Path.cwd()/'small-bs-opt-recovery-before1024.json').write_text(json.dumps(result))
 assert len(result['nodes'])==8 and all(n.get('cleanup',{}).get('owned_remaining')==0 for n in result['nodes']),'OWNED_CLEANUP_UNCONFIRMED'

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']=='small-bs-opt-e5b6781b-20261214-2'
 batch=args['batch'];assert batch in [2,3,4,5]
 connection={k:args[k] for k in ['jump','port']}
 if batch==5:
  previous=json.loads((Path.cwd()/'small-bs-opt-run-batch2.json').read_text())
  assert previous['run_id']==args['run_id'] and previous['state']=='WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
  recover(connection)
 else:
  previous_id={2:5,3:2,4:3}[batch]
  previous=json.loads((Path.cwd()/('small-bs-opt-run-batch'+str(previous_id)+'.json')).read_text())
  assert previous['run_id']==args['run_id'] and previous['state']=='BATCH_COMPLETE'
  assert all(n.get('rc')==0 and n.get('owned_remaining')==0 for group in previous['workers'] for n in group['nodes'])
 if batch==5:
  (Path.cwd()/'small-bs-opt-interrupted-batch2.json').write_text(json.dumps(previous))
  expected=hashlib.sha256(WORKER.encode()).hexdigest()
  result=invoke(connection,'WORKER='+repr(WORKER)+'\n'+DEPLOY,45)
  (Path.cwd()/'small-bs-opt-worker1024-deploy.json').write_text(json.dumps(result))
  assert len(result['nodes'])==8 and all(n.get('worker_sha256')==expected for n in result['nodes']),'WORKER_DEPLOY_FAILED'
 runner=configure();runner.main()

if __name__=='__main__':main()
