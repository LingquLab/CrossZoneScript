"""Private CANN compatibility fixes and guarded O3/O4 measurements."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent
PATCH=r'''
import shutil
original=pathlib.Path(d['python']).parent.parent/'lib/python3.11/site-packages/deep_ep'
venv=r/'compat-venv';subprocess.run([d['python'],'-m','venv','--system-site-packages',str(venv)],check=True,timeout=90)
py=venv/'bin/python';site=pathlib.Path(subprocess.check_output([str(py),'-c',"import sysconfig;print(sysconfig.get_path('purelib'))"],text=True).strip());pkg=site/'deep_ep'
shutil.copytree(original,pkg,ignore=shutil.ignore_patterns('__pycache__'))
changes=[]
p=pkg/'include/deep_ep/comm/rdma_batch_encode.hpp'
if p.exists():
 t=p.read_text();assert 'CMPMODE::' in t;t=t.replace('CMPMODE::','AscendC::CMPMODE::');p.write_text(t);changes.append('Qualify AscendC::CMPMODE')
p=pkg/'include/deep_ep/comm/rdma_wire.hpp';t=p.read_text();old='DEEPEP_RDMA_INLINE uint32_t wqe_blocks(uint32_t count)';assert t.count(old)==1;t=t.replace(old,'DEEPEP_RDMA_INLINE constexpr uint32_t wqe_blocks(uint32_t count)');p.write_text(t);changes.append('constexpr wqe_blocks')
launch=r/'launch.sh';t=launch.read_text().replace(shlex.quote(d['python']),shlex.quote(str(py))).replace(str(original/'.libs'),str(pkg/'.libs'));launch.write_text(t)
(r/'compatibility-changes.json').write_text(json.dumps({'base_build':BUILD,'base_wheel_sha256':WHEEL,'changes':changes,'private_package':str(pkg),'baseline_unmodified':True}))
'''

def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 template.PREP+=PATCH
 source=(HERE/'diagnose_dcd_mtu.py').read_text().replace('dcd-mtu-6473-once.json','o3o4-compat-mtu-once.json').replace('dcd-mtu-preparation.json','o3o4-compat-mtu-preparation.json').replace('dcd-mtu-restoration.json','o3o4-compat-mtu-restoration.json').replace('dcd-mtu-aligned-run','o3o4-compat-run').replace('/dcd-mtu-aligned-','/o3o4-compat-')
 source=source.replace('for label,rev in specs.SPECS[:1]:','for label,rev in specs.SPECS[4:6]:')
 ns={'__name__':'compatibility_run','__file__':str(HERE/'diagnose_dcd_mtu.py')};exec(compile(source,'compatibility-run.py','exec'),ns);ns['main']()

if __name__=='__main__':main()
