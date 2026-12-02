"""Isolate device12/hrn5_6 using the already validated matched TileXR test."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 from pidfd_compat import patch_guard
 source=(HERE/'run_newpair_tilexr_link.py').read_text()
 replacements={"guard=(HERE/'guard_finish_on_foreign.py').read_text()":"guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())","agent_python='/usr/bin/python3'":"agent_python='/root/ep8flow/bin/python'","'TILEXR_RDMA_DEVICE':'hrn5_0'":"'TILEXR_RDMA_DEVICE':'hrn5_6'","str(rank),'0','512'":"str(rank),'12','512'",'newpair-tilexr-link-status.json':'newpair-device12-status.json'}
 for old,new in replacements.items():
  assert old in source,old
  source=source.replace(old,new)
 ns={'__name__':'device12_link','__file__':str(HERE/'run_newpair_tilexr_link.py'),'patch_guard':patch_guard}
 exec(compile(source,'device12-link.py','exec'),ns);ns['main']()
if __name__=='__main__':main()
