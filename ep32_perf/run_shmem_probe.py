"""Guarded minimal SHMEM ROCE probe on healthy device13; no dispatch kernel."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 from pidfd_compat import patch_guard
 source=(HERE/'run_newpair_tilexr_link.py').read_text()
 changes={"guard=(HERE/'guard_finish_on_foreign.py').read_text()":"guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())","agent_python='/usr/bin/python3'":"agent_python='/root/ep8flow/bin/python'",'newpair-tilexr-link-status.json':'newpair-shmem-probe-status.json',"'TILEXR_RDMA_DEVICE':'hrn5_0'":"'TILEXR_RDMA_DEVICE':'hrn5_6'","build+'/install/lib:/root/deepep-validation-6473-newpair-v1/comm/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'":"'/root/deepep-validation-6473-newpair-v1/source/third-party/shmem/install/shmem/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'","[build+'/bench-build/bench',str(rank),'0','512','512','2','0',build+'/bench-build/bench_kernel.o','--run','1']":"['/root/deepep-validation-6473-newpair-v1/shmem-link-probe-v1/probe',str(rank),'13']","s.get('completed')==512":"s.get('completed')==2"}
 for old,new in changes.items():
  assert old in source,old
  source=source.replace(old,new)
 ns={'__name__':'shmem_probe','__file__':str(HERE/'run_newpair_tilexr_link.py'),'patch_guard':patch_guard}
 exec(compile(source,'shmem-probe.py','exec'),ns);ns['main']()
if __name__=='__main__':main()
