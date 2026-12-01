"""Independent scheduling and state-writeback experiments; fixed queue policies."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 import test_o3_o4_fixes as compat
 original=template.PREP
 for variant in ['v0','v1','v2','v3']:
  template.PREP=original
  dispatch=(HERE/'p5p6_headers'/((variant if variant in ['v1','v3'] else 'v0')+'_dispatch.hpp')).read_text()
  rdma=(HERE/'p5p6_headers'/('v2_rdma.hpp' if variant=='v2' else 'v0_rdma.hpp')).read_text()
  headers={'dispatch':dispatch,'rdma':rdma,'encoder':(HERE/'fusion_headers/rdma_batch_encode.hpp').read_text()}
  patch=compat.PATCH;a=patch.index("p=pkg/'include/deep_ep/comm/rdma_batch_encode.hpp'");b=patch.index("p=pkg/'include/deep_ep/comm/rdma_wire.hpp'")
  patch=patch[:a]+"(pkg/'include/deep_ep/impls/ep/ubx_dispatch.hpp').write_text(EXPERIMENT_HEADERS['dispatch'])\n(pkg/'include/deep_ep/comm/rdma.hpp').write_text(EXPERIMENT_HEADERS['rdma'])\n(pkg/'include/deep_ep/comm/rdma_batch_encode.hpp').write_text(EXPERIMENT_HEADERS['encoder'])\nchanges.append(EXPERIMENT_NAME)\n"+patch[b:]
  template.PREP+='\nEXPERIMENT_HEADERS='+repr(headers)+'\nEXPERIMENT_NAME='+repr(variant)+'\n'+patch
  s=(HERE/'diagnose_dcd_mtu.py').read_text().replace('dcd-mtu-6473-once.json','context-'+variant+'-mtu-once.json').replace('dcd-mtu-preparation.json','context-'+variant+'-preparation.json').replace('dcd-mtu-restoration.json','context-'+variant+'-restoration.json').replace('dcd-mtu-aligned-run','context-'+variant+'-run').replace('/dcd-mtu-aligned-','/context-'+variant+'-')
  s=s.replace('for label,rev in specs.SPECS[:1]:','for label,rev in specs.SPECS[6:7]:')
  ns={'__name__':'context_experiment','__file__':str(HERE/'diagnose_dcd_mtu.py')};exec(compile(s,'context-'+variant+'.py','exec'),ns)
  print('{"starting_variant":"'+variant+'"}',flush=True);ns['main']()

if __name__=='__main__':main()
