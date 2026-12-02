"""New-pair link validation with pidfd-compatible Python guard."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 from pidfd_compat import patch_guard
 source=(HERE/'run_newpair_tilexr_link.py').read_text()
 source=source.replace("guard=(HERE/'guard_finish_on_foreign.py').read_text()", "guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())")
 source=source.replace("agent_python='/usr/bin/python3'","agent_python='/root/ep8flow/bin/python'")
 source=source.replace('newpair-tilexr-link-status.json','newpair-tilexr-link-v2-status.json')
 ns={'__name__':'link_v2','__file__':str(HERE/'run_newpair_tilexr_link.py'),'patch_guard':patch_guard}
 exec(compile(source,'newpair-link-v2.py','exec'),ns);ns['main']()

if __name__=='__main__':main()
