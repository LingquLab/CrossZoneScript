"""Restore historical SHMEM libraries and device kernel in private experiment."""
import concurrent.futures
import json
import pathlib
import runpy
import shlex
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
HASHES = {
    'libshmem.so': '3d6d3b2f16902f01417edce927285be792f1b7e5b03cf956c341190b44eee1eb',
    'libshmem_utils.so': '605919f53ec7f8924b2241169b74e67ada58bb7b98e3cfd70f676166fc930c81',
    'aclshmem_bootstrap_uid.so': '19f06c158458ce2bfd6ccef137dbf5b481f29e0d5fc3d04da4e8c7bce08fd5dd',
    'aclshmem_bootstrap_config_store.so': 'f752555d3d0861e32718ac21482626d80b8c8c82e53ddcf50955e72d254e3209',
}
OLD = '/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/latest-a83011cb7e8a/.venv/lib/python3.11/site-packages/deep_ep/.libs'
STAGE = '/root/deepep-test-validation/dcd-oldshmem-stage-6473-v1'
REUSE_STAGE = True
RUN_TAG = 'dcd-oldshmem-v2'
PATCH = r'''
import shutil
original=pathlib.Path(d['python']).parent.parent/'lib/python3.11/site-packages/deep_ep'
venv=r/'historical-shmem-venv'
subprocess.run([d['python'],'-m','venv','--system-site-packages',str(venv)],check=True,timeout=90)
py=venv/'bin/python'
site=pathlib.Path(subprocess.check_output([str(py),'-c',"import sysconfig;print(sysconfig.get_path('purelib'))"],text=True).strip())
shutil.copytree(original,site/'deep_ep',ignore=shutil.ignore_patterns('__pycache__'))
for name,expected in OLD_HASHES.items():
    src=pathlib.Path(OLD_STAGE)/name
    assert hashlib.sha256(src.read_bytes()).hexdigest()==expected
    shutil.copyfile(src,site/'deep_ep/.libs'/name)
info_path=site/'deep_ep/_build_info.json'
info=json.loads(info_path.read_text());info['shmem_runtime']=OLD_HASHES;info['diagnostic_runtime_substitution']={'historical_SHMEM':True,'native_extension_unchanged':True};info_path.write_text(json.dumps(info))
launch=r/'launch.sh';script=launch.read_text()
assert shlex.quote(d['python']) in script
script=script.replace(shlex.quote(d['python']),shlex.quote(str(py))).replace(str(original/'.libs'),str(site/'deep_ep/.libs'))
# Record every rank's actual mapped SHMEM library after native import.
audit=r/'audit';audit.mkdir()
(site/'sitecustomize.py').write_text("import atexit,os,pathlib,json,hashlib\n@atexit.register\ndef save():\n try:\n  rows={}\n  for line in pathlib.Path('/proc/self/maps').read_text().splitlines():\n   p=line.split()[-1]\n   if '/deep_ep/.libs/' in p and pathlib.Path(p).is_file():rows[p]=hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()\n  if rows:pathlib.Path("+repr(str(audit))+",str(os.getpid())+'.json').write_text(json.dumps(rows))\n except Exception:pass\n")
launch.write_text(script)
env=dict(x.split('=',1) for x in subprocess.check_output(['bash','-c','source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null; env -0']).decode().split('\0') if '=' in x)
env['LD_LIBRARY_PATH']=str(site/'deep_ep/.libs')+':'+env.get('LD_LIBRARY_PATH','')
probe=subprocess.run([str(py),'-c',"import torch,torch_npu,deep_ep,pathlib; from deep_ep._native import require_native; require_native('diagnostic'); assert pathlib.Path(deep_ep.__file__).resolve().is_relative_to(pathlib.Path("+repr(str(site))+"));print(deep_ep.__file__)"],env=env,capture_output=True,text=True,timeout=30)
(r/'cpu-import.log').write_text(probe.stdout+probe.stderr)
assert probe.returncode==0,'Historical SHMEM private package CPU import failed'
(r/'old-shmem-provenance.json').write_text(json.dumps({'diagnostic_only':True,'libraries':OLD_HASHES,'python':str(py),'CANN_runtime':'9.3.0'}))
'''

def main():
    sys.path.insert(0, str(HERE))
    import diagnose_dcd_t101_kernel as kernel
    import run_roce433_pair as template
    base = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b')
    shared = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    m = runpy.run_path(str(shared/'productfa10-performance-driver.py'))
    if not REUSE_STAGE:
        with (base/'dcd-oldshmem-transfer-once.json').open('x') as f:
            json.dump({'status':'CLAIMED','destination':STAGE},f)
        p = subprocess.run(m['PRE']+['root@90.90.93.86','tar -cf - -C '+shlex.quote(OLD)+' '+shlex.join(list(HASHES))],capture_output=True,timeout=60)
        assert p.returncode==0, 'Historical library archive failed'
        archive=base/'dcd-historical-shmem.tar';archive.write_bytes(p.stdout)
        q = subprocess.run(m['PRE']+['root@90.90.93.81','mkdir '+shlex.quote(STAGE)+' && tar -xf - -C '+shlex.quote(STAGE)],input=p.stdout,capture_output=True,timeout=60)
        assert q.returncode==0, 'Private historical library staging failed'
    template.PREP += '\nOLD_HASHES='+repr(HASHES)+'\nOLD_STAGE='+repr(STAGE)+' if RANK==0 else '+repr(OLD)+'\n'+PATCH+kernel.PATCH
    source=(HERE/'run_ubx_matrix.py').read_text().replace('for label,rev in specs.SPECS:', 'for label,rev in specs.SPECS[:1]:').replace('ubx-matrix-run',RUN_TAG+'-run').replace("root='/root/deepep-test-validation/ubxmatrix-'", "root='/root/deepep-test-validation/"+RUN_TAG+"-'")
    ns={'__name__':'old_shmem_diagnostic','__file__':str(HERE/'run_ubx_matrix.py')}
    exec(compile(source,'old-shmem-diagnostic.py','exec'),ns)
    ns['main']()
    result=json.loads((base/(RUN_TAG+'-run-status.json')).read_text());root=result['results'][0]['root']
    code="import pathlib,json,hashlib; r=pathlib.Path(ROOT); audits=[json.loads(p.read_text()) for p in (r/'audit').glob('*.json')]; hashes=sorted(set(v for d in audits for v in d.values())); print(json.dumps({'kernel_sha256':[hashlib.sha256(p.read_bytes()).hexdigest() for p in (r/'jit-cache/cache').glob('*/kernel.o')],'rank_process_audits':len(audits),'loaded_library_hashes':hashes}))"
    def check(h):return {'host':h,'evidence':m['remote'](h,'ROOT='+repr(root)+'\n'+code,45)}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(check,['90.90.93.81','90.90.93.86']))
    print(json.dumps({'diagnostic_only':True,'runtime_provenance':rows}))

if __name__=='__main__':
    main()
