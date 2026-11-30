"""Run the user-requested minimal Torch/NPU checks before any wheel rebuild.

One jointly guarded experiment visits all sixteen runtime devices on each host.
It checks import, actual device count, H2D/D2H, FP32 add/matmul, BF16 conversion
and stream synchronization. This is not a benchmark or RDMA validation.
"""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import runpy
import sys
import uuid

from coordinator import wait_then_run


SMOKE = r'''
import pathlib,json,sys,os,traceback
root=pathlib.Path(__file__).parent;rows=[];versions={}
try:
 home=pathlib.Path(os.environ.get('ASCEND_HOME_PATH','/missing')).resolve();cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0').resolve()
 assert home==cann or cann in home.parents,'Foundation did not source CANN9.3'
 import torch
 import torch_npu
 torch.set_num_threads(1)
 versions={'python':sys.version,'torch':str(torch.__version__),'torch_npu':str(getattr(torch_npu,'__version__','unknown')),'torch_path':torch.__file__,'torch_npu_path':torch_npu.__file__,'ASCEND_HOME_PATH':os.environ.get('ASCEND_HOME_PATH')}
 n=int(torch.npu.device_count());versions['runtime_device_count']=n
 assert n==16,'Expected 16 runtime devices, found '+str(n)
 reference=torch.arange(256,dtype=torch.float32).reshape(16,16)/64.0
 add=reference+reference+1.0;product=reference@reference.t();bf16=reference.to(torch.bfloat16).to(torch.float32)
 for device in range(n):
  torch.npu.set_device(device)
  a=reference.to('npu:'+str(device))
  actual_add=a+a+1.0;actual_product=a@a.t();actual_bf16=a.to(torch.bfloat16).to(torch.float32)
  torch.npu.synchronize()
  checks={'H2D_D2H':torch.equal(a.cpu(),reference),'FP32_add':torch.equal(actual_add.cpu(),add),'FP32_matmul':torch.allclose(actual_product.cpu(),product,rtol=1e-5,atol=1e-5),'BF16_roundtrip':torch.equal(actual_bf16.cpu(),bf16)}
  assert all(checks.values()),'Basic tensor result mismatch on device '+str(device)+': '+str(checks)
  rows.append({'runtime_device':device,'checks':checks,'status':'PASS'})
  (root/'foundation-progress.json').write_text(json.dumps({'versions':versions,'devices':rows},indent=2))
 maps=[]
 for line in pathlib.Path('/proc/self/maps').read_text().splitlines():
  if any(s in line for s in ['libascendcl.so','libtorch_npu.so','libtorch_python.so','libtorch.so','libc10.so','libruntime.so','libhccl.so']):
   fields=line.split()
   if fields and fields[-1].startswith('/'):maps.append(fields[-1])
 maps=sorted(set(maps));assert not any('9.2' in p for p in maps),'Old9.2 library loaded'
 result={'status':'PASS','versions':versions,'devices':rows,'loaded_libraries':maps,'no_RDMAtest_or_benchmark':True}
 (root/'foundation-result.json').write_text(json.dumps(result,indent=2))
except Exception as e:
 (root/'foundation-traceback.log').write_text(traceback.format_exc())
 result={'status':'FAIL','versions':versions,'devices':rows,'first_error':type(e).__name__+': '+str(e)}
 (root/'foundation-result.json').write_text(json.dumps(result,indent=2))
 raise
'''


def main():
    base = Path.cwd()
    assert base.name == 'b62d45ee-064f-4028-a400-c89df48a7829'
    loc = json.loads((base / 'cann93-deepep-series-location.json').read_text())
    archive = Path(loc['archive'])
    policy = json.loads((archive / 'authorization-and-policy.json').read_text())
    assert policy['TileXR_enabled'] is False
    assert policy['monitor_state'] == 'DEPLOYED_PREVALIDATED', 'Guard/loader deployment has not passed'
    policy.update(foundation_status='PENDING', build_gate='BLOCKED_UNTIL_FOUNDATION_PASS',
                  current_phase='User requested basic Torch/NPU checks before wheel/JIT rebuild')
    (archive / 'authorization-and-policy.json').write_text(json.dumps(policy, indent=2))
    deployments = json.loads((archive / 'monitor-deployment.json').read_text())
    module = runpy.run_path(str(base / 'productfa10-performance-driver.py'))
    hosts = module['HOSTS']
    nonce = uuid.uuid4().hex
    root = '/root/deepep-test-validation/' + loc['series'] + '-foundation-' + nonce[:8]
    local = archive / ('foundation-' + nonce[:8])
    local.mkdir()
    configurations, agents = {}, {}
    compile(SMOKE, 'foundation-smoke.py', 'exec')

    for deployment in deployments:
        host, dep = deployment['host'], deployment['result']
        assert dep['status'] == 'GUARD_DEPLOYED_LOADER_PASS'
        create = ('import pathlib,json,hashlib\np=pathlib.Path(' + repr(root) +
                  ');p.mkdir();s=p/"foundation-smoke.py";s.write_text(' + repr(SMOKE) +
                  ',encoding="utf-8");print(json.dumps({"script_sha256":hashlib.sha256(s.read_bytes()).hexdigest()}))')
        installed = module['remote'](host, create, 30)
        assert installed['script_sha256'] == hashlib.sha256(SMOKE.encode()).hexdigest()
        dirs = dep['loader']['torch_library_dirs']
        env = dict(LD_LIBRARY_PATH=':'.join(dirs + [
            '/usr/local/Ascend/cann-9.3.0/lib64',
            '/usr/local/Ascend/cann-9.3.0/x86_64-linux/lib64',
            '/usr/local/Ascend/driver/lib64/driver',
            '/usr/local/Ascend/driver/lib64/common']),
            TORCH_DEVICE_BACKEND_AUTOLOAD='0', OMP_NUM_THREADS='1',
            PYTHONDONTWRITEBYTECODE='1')
        argv = ['bash', '--noprofile', '--norc', '-c',
                'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && '
                'exec "$@"',
                'bash', '/home/z00825995/envs/py311_zzh/bin/python', root + '/foundation-smoke.py']
        configurations[host] = dict(argv=argv, cwd=root, environment=env, nonce=nonce,
                                    agent_python=dep['agent_python'],
                                    evidence_root=root + '/guard', launch_ledger=root + '/launch-once.json',
                                    launcher_timeout=300, run_interval=2, probe_budget=8,
                                    heartbeat_timeout=8, term_grace=3)
        agents[host] = dep['guard']
    (local / 'launch-plan.json').write_text(json.dumps(configurations, indent=2))
    execution = wait_then_run(module['PRE'], hosts, agents, configurations, local,
                              base / 'cann93-deepep-experiment.lock', wait_seconds=900)
    (local / 'distributed-execution.json').write_text(json.dumps(execution, indent=2))

    def harvest(host):
        code = r'''import pathlib,json
p=pathlib.Path(ROOT);result=p/'foundation-result.json'
if result.is_file():print(json.dumps(json.loads(result.read_text())))
else:
 logs=sorted(p.glob('guard-*/launcher.log'));error=None
 for log in logs:
  lines=log.read_text(errors='replace').splitlines()
  selected=[s for s in lines if any(t in s for t in ['ImportError:','ModuleNotFoundError:','RuntimeError:','AssertionError:'])]
  if selected:error={'log':str(log),'message':selected[0][:600]};break
 print(json.dumps({'status':'NO_FOUNDATION_RESULT','first_error':error,'root':str(p)}))
'''
        try:
            return dict(host=host, result=module['remote'](host, 'ROOT=' + repr(root) + '\n' + code, 30))
        except Exception as e:
            return dict(host=host, result=dict(status='HARVEST_FAILED', first_error=str(e)[-400:]))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(harvest, hosts))
    (local / 'foundation-results-full.json').write_text(json.dumps(results, indent=2))
    passed = execution['process_execution_accepted'] and all(
        r['result'].get('status') == 'PASS' and len(r['result'].get('devices', [])) == 16 for r in results)
    policy.update(foundation_status='PASS' if passed else execution['status'],
                  foundation_archive=str(local), build_gate='OPEN' if passed else 'BLOCKED',
                  current_phase='Basic Torch/NPU checks complete' if passed else 'Foundation stopped; no build/JIT launch')
    (archive / 'authorization-and-policy.json').write_text(json.dumps(policy, indent=2))
    summary = dict(status='FOUNDATION_PASS' if passed else 'FOUNDATION_NOT_ACCEPTED',
                   execution_status=execution['status'], reason=execution.get('reason'),
                   hosts=[dict(host=r['host'], status=r['result'].get('status'),
                               versions=r['result'].get('versions'),
                               passed_devices=len(r['result'].get('devices', [])),
                               first_error=r['result'].get('first_error')) for r in results],
                   wheel_JIT_build_started=False, TileXR_enabled=False,
                   monitor='single experiment lock; both-host recent arm; owned pidfd cleanup; interrupted results rejected',
                   scope='Torch import + 16-device tensor correctness per host, not RDMA or performance validation',
                   archive=str(local))
    (local / 'foundation-summary.json').write_text(json.dumps(summary, indent=2))
    text = json.dumps(summary)
    assert len(text.encode()) < 2700
    print(text)


if __name__ == '__main__':
    main()
