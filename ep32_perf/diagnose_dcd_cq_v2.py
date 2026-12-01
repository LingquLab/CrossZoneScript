"""After matrix completion, reproduce dcd with isolated CQ diagnostics only."""
import pathlib,json,time,runpy,sys
HERE=pathlib.Path(__file__).resolve().parent
PATCH=r'''
import shutil
base_package=pathlib.Path(d['python']).parent.parent/'lib/python3.11/site-packages/deep_ep'
overlay=r/'diagnostic-python';overlay.mkdir()
shutil.copytree(base_package,overlay/'deep_ep',ignore=shutil.ignore_patterns('__pycache__'))
header=overlay/'deep_ep/_kernel_src/shmem/src/device/gm2gm/engine/rdma_backends/rdma_device_backend_hns_1825.hpp'
text=header.read_text()
a='if (!cqe_ready) {'
# The post-loop occurrence (not the in-loop cache invalidate).
marker='        if (!cqe_ready) {\n            // No CQE'
assert marker in text
text=text.replace(marker,'        if (!cqe_ready) {\n            AscendC::printf("DCD_CQ_DIAG timeout pe=%u qp=%u cq_tail=%u sq_head=%u\\n", pe, qp_idx, cur_tail, target_sq_head);\n            // No CQE',1)
marker='            status = cqe->syndrome;'
assert text.count(marker)==1
text=text.replace(marker,marker+'\n            AscendC::printf("DCD_CQ_DIAG error pe=%u qp=%u syndrome=%u cq_tail=%u sq_head=%u qpn=%u wqe=%u\\n", pe, qp_idx, uint32_t(status), cur_tail, target_sq_head, uint32_t(cqe->owner_id_qpn & 0xfffffU), uint32_t(cqe->wqe_counter));',1)
header.write_text(text)
# The ST deliberately loads from sysconfig site-packages, ignoring PYTHONPATH.
venv=r/'diagnostic-venv'
subprocess.run([d['python'],'-m','venv','--system-site-packages',str(venv)],check=True,timeout=90)
diagpy=venv/'bin/python'
site=pathlib.Path(subprocess.check_output([str(diagpy),'-c',"import sysconfig;print(sysconfig.get_path('purelib'))"],text=True).strip())
shutil.copytree(overlay/'deep_ep',site/'deep_ep')
cann_env=dict(x.split('=',1) for x in subprocess.check_output(['bash','-c','source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null; env -0']).decode().split('\0') if '=' in x)
cann_env['LD_LIBRARY_PATH']=str(site/'deep_ep/.libs')+':'+cann_env.get('LD_LIBRARY_PATH','')
probe=subprocess.run([str(diagpy),'-c',"import deep_ep,pathlib; assert pathlib.Path(deep_ep.__file__).resolve().is_relative_to(pathlib.Path("+repr(str(site))+")); print(deep_ep.__file__)"],capture_output=True,text=True,timeout=30,env=cann_env)
assert probe.returncode==0,'Diagnostic package not loaded'
# Compile only, validating that diagnostics reach the generated device binary.
import os
cached=pathlib.Path('/root/deepep-test-validation/ubxmatrix-dcd-f1901cc60920/jit-cache/cache/dispatch.ad455cfe80d6139194ecf65ceffd1e84')
meta=json.loads((cached/'meta.json').read_text());tokens=shlex.split(meta['command']);split=tokens.index('&&');out=r/'cpu-jit-proof';out.mkdir()
def rewrite(args):
    vals=[]
    old=meta['config']['python_library_root']
    for x in args:
        x=x.replace(old,str(site/'deep_ep'))
        if x.endswith('/kernel.asc'):x=str(cached/'kernel.asc')
        elif x.endswith('/kernel.rel.o'):x=str(out/'kernel.rel.o')
        elif x.endswith('/kernel.o'):x=str(out/'kernel.o')
        vals.append(x)
    return vals
cmd='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\n'+shlex.join(rewrite(tokens[:split]))+'\n'+shlex.join(rewrite(tokens[split+1:]))+'\n'
with (out/'build.log').open('wb') as log:compiled=subprocess.run(['bash','-c',cmd],stdout=log,stderr=subprocess.STDOUT,timeout=300)
assert compiled.returncode==0,'Diagnostic CPU JIT compile failed'
strings=subprocess.check_output(['strings',str(out/'kernel.o')],text=True)
assert 'DCD_CQ_DIAG error' in strings and 'DCD_CQ_DIAG timeout' in strings,'Diagnostic strings absent'
(out/'proof.json').write_text(json.dumps({'diagnostic_package':str(site/'deep_ep'),'compile_pass':True,'diagnostic_strings_present':True,'device_launch':False}))
launch=r/'launch.sh';script=launch.read_text();assert shlex.quote(d['python']) in script
script=script.replace(shlex.quote(d['python']),shlex.quote(str(diagpy)))
launch.write_text(script)
(r/'diagnostic-provenance.json').write_text(json.dumps({'baseline_revision':REV,'baseline_build':BUILD,'baseline_wheel_sha256':WHEEL,'modified_header':str(header),'diagnostic_only':True,'change':'Print CQ timeout or error syndrome; preserve original trap and queue behavior'}))
'''
def main():
 sys.path.insert(0,str(HERE))
 base=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b');sf=base/'ubx-matrix-run-status.json';deadline=time.monotonic()+10800
 while True:
  d=json.loads(sf.read_text())
  if d.get('status')=='COMPLETED':break
  assert not str(d.get('status')).startswith('STOPPED'),'Matrix stopped; do not launch diagnostic'
  assert time.monotonic()<deadline,'Matrix still running; diagnostic not launched'
  time.sleep(30)
 assert d.get('current') is None and len(d['results'])==8 and all(x.get('cleanup_confirmed') is True for x in d['results'])
 import run_roce433_pair as template
 template.PREP+=PATCH
 source=(HERE/'run_ubx_matrix.py').read_text().replace("for label,rev in specs.SPECS:","for label,rev in specs.SPECS[:1]:").replace('ubx-matrix-run','dcd-cq-diagnostic-v2-run').replace("root='/root/deepep-test-validation/ubxmatrix-'","root='/root/deepep-test-validation/dcd-cq-diag-v2-'")
 # REV must reach the isolated package provenance, not alter baseline assertions.
 template.PREP=template.PREP.replace("'baseline_revision':REV","'baseline_revision':'dcd2752567d0b6611ce43ba4802f639b2f3b4b82'")
 ns={'__name__':'diagnostic_matrix','__file__':str(HERE/'run_ubx_matrix.py')};exec(compile(source,'diagnostic-matrix.py','exec'),ns);ns['main']()
 result=json.loads((base/'dcd-cq-diagnostic-v2-run-status.json').read_text());root=result['results'][0]['root']
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(state/'productfa10-performance-driver.py'));rows=[]
 code="import pathlib,json; r=pathlib.Path(ROOT); rows=[]\nfor p in [r/'guard-active-once/launcher.log']+list((r/'logs/ascend').glob('**/*.log')):\n if p.is_file():\n  for line in p.read_text(errors='replace').splitlines():\n   if 'DCD_CQ_DIAG' in line:rows.append(line[:500])\n if len(rows)>=8:break\nprint(json.dumps({'cq_diagnostics':rows[:8]}))"
 for h in ['90.90.93.81','90.90.93.86']:rows.append({'host':h,'result':m['remote'](h,'ROOT='+repr(root)+'\n'+code,60)})
 (base/'dcd-cq-diagnostic-v2-summary.json').write_text(json.dumps(rows));print(json.dumps({'diagnostic_only':True,'root':root,'hosts':rows}))
if __name__=='__main__':main()
