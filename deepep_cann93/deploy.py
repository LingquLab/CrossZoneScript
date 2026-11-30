"""Deploy the audited guard and verify command-local CANN9.3 loader closure."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import runpy


REMOTE = r'''
import pathlib,json,os,hashlib,subprocess,importlib.util,signal
root=pathlib.Path(ROOT);root.mkdir(parents=True,exist_ok=False)
p=root/'guard.py';p.write_text(GUARD,encoding='utf-8');assert hashlib.sha256(p.read_bytes()).hexdigest()==GUARD_SHA
assert hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'),'pidfd support missing'
fd=os.pidfd_open(os.getpid());os.close(fd)
spec=importlib.util.spec_from_file_location('cann93_guard',p);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
resource=mod.snapshot(None,8);(root/'initial-readonly-resource-state.json').write_text(json.dumps(resource,indent=2))
home=pathlib.Path('/usr/local/Ascend/cann-9.3.0').resolve();setup=home/'set_env.sh'
if not setup.is_file():setup=pathlib.Path('/usr/local/Ascend/ascend-toolkit/set_env.sh')
py='/home/z00825995/envs/py311_zzh/bin/python';env=dict(os.environ)
for k in ['PATH','LD_LIBRARY_PATH','PYTHONPATH']:
 if k in env:env[k]=':'.join(s for s in env[k].split(':') if '9.2' not in s)
probe=r"""import pathlib,os,importlib.util,subprocess,json
home=pathlib.Path(os.environ['ASCEND_HOME_PATH']).resolve();root=pathlib.Path('/usr/local/Ascend/cann-9.3.0').resolve();assert home==root or root in home.parents
dirs=[str(pathlib.Path(next(iter(importlib.util.find_spec(n).submodule_search_locations)))/'lib') for n in ['torch','torch_npu']]
env=dict(os.environ);env['LD_LIBRARY_PATH']=':'.join(dirs+[env.get('LD_LIBRARY_PATH','')]);p=subprocess.run(['ldd',dirs[1]+'/libtorch_npu.so'],capture_output=True,text=True,env=env,timeout=20)
print(json.dumps({'torch_library_dirs':dirs,'missing':[s.strip() for s in p.stdout.splitlines() if 'not found' in s],'old9_2':[s.strip() for s in p.stdout.splitlines() if '9.2' in s],'ldd_exit':p.returncode,'CANN_root':str(home)}))
"""
r=subprocess.run(['bash','--noprofile','--norc','-c','source "$1" >/dev/null 2>&1 && exec "$2" -','bash',str(setup),py],input=probe,env=env,capture_output=True,text=True,timeout=45)
assert r.returncode==0,'Loader probe failed: '+r.stderr[-350:]
loader=json.loads(r.stdout);ok=loader['ldd_exit']==0 and not loader['missing'] and not loader['old9_2'];result={'status':'GUARD_DEPLOYED_LOADER_PASS' if ok else 'LOADER_BLOCKED','guard':str(p),'guard_sha256':GUARD_SHA,'pidfd_supported':True,'loader':loader,'initial_resources_available':resource['available'],'initial_resource_reason':resource.get('reason'),'device_launch':False}
(root/'deployment-receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''


def main():
    base = Path.cwd()
    assert base.name == 'b62d45ee-064f-4028-a400-c89df48a7829'
    location = json.loads((base / 'cann93-deepep-series-location.json').read_text())
    archive = Path(location['archive'])
    policy = json.loads((archive / 'authorization-and-policy.json').read_text())
    assert policy['TileXR_enabled'] is False
    guard = Path(__file__).with_name('guard.py').read_text()
    digest = hashlib.sha256(guard.encode()).hexdigest()
    root = '/root/deepep-test-validation/' + location['series'] + '-support'
    prefix = 'ROOT=' + repr(root) + '\nGUARD=' + repr(guard) + '\nGUARD_SHA=' + repr(digest) + '\n'
    module = runpy.run_path(str(base / 'productfa10-performance-driver.py'))

    def one(host):
        try:
            return dict(host=host, result=module['remote'](host, prefix + REMOTE, 85))
        except Exception as e:
            return dict(host=host, result=dict(status='DEPLOYMENT_FAILED',
                        first_error=(type(e).__name__ + ': ' + str(e))[-500:]))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(one, module['HOSTS']))
    ok = all(r['result']['status'] == 'GUARD_DEPLOYED_LOADER_PASS' for r in results)
    policy.update(monitor_state='DEPLOYED_PREVALIDATED' if ok else 'DEPLOYMENT_BLOCKED',
                  monitor_guard_sha256=digest, monitor_cpu_regressions=8,
                  waiting_interval_seconds=30, running_interval_seconds=2,
                  probe_budget_seconds=8, heartbeat_interval_seconds=1,
                  heartbeat_timeout_seconds=8, term_grace_seconds=3,
                  admission='both recent cross-host arm receipts, then launch once',
                  concurrency='session-wide OS lock; at most one distributed experiment',
                  kill_policy='pidfds of verified created launcher and nonce-tagged children only',
                  interruption='reject all interrupted samples; do not launch dependent cases',
                  reservation='not atomic; probe, abort and signal latency recorded')
    (archive / 'authorization-and-policy.json').write_text(json.dumps(policy, indent=2))
    (archive / 'monitor-deployment.json').write_text(json.dumps(results, indent=2))
    out = dict(series=location['series'], TileXR_enabled=False, device_launch=False,
               status=policy['monitor_state'], hosts=results,
               monitor_policy={k: policy[k] for k in ['waiting_interval_seconds',
                   'running_interval_seconds', 'probe_budget_seconds', 'heartbeat_timeout_seconds',
                   'term_grace_seconds', 'concurrency', 'reservation']},
               compile_and_device_compatibility='pending fresh build and guarded device checks',
               archive=str(archive))
    text = json.dumps(out)
    assert len(text.encode()) < 2700
    print(text)


if __name__ == '__main__':
    main()
