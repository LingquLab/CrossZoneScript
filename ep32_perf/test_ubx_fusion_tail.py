"""Private O1+O3+O4+O5 fusion; signal only the final WR of each 4-WR batch."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 import test_o3_o4_fixes as compat
 headers={name:(HERE/'fusion_headers'/name).read_text() for name in ['ubx_dispatch.hpp','rdma_batch_encode.hpp','rdma_wire_tail.hpp']}
 headers['ubx_dispatch.hpp']=headers['ubx_dispatch.hpp'].replace('const bool commit=batch==3U || task+1U==owned.first+owned.count;', 'const bool tail=task+1U==owned.first+owned.count;\n        const bool commit=batch==3U || tail;').replace('chunk+count==batch);','tail && chunk+count==batch);').replace('io,512U,batch,batch*2U);','io,512U,batch,batch*2U,tail);')
 patch=compat.PATCH
 start=patch.index("p=pkg/'include/deep_ep/comm/rdma_batch_encode.hpp'")
 end=patch.index("p=pkg/'include/deep_ep/comm/rdma_wire.hpp'")
 patch=patch[:start]+"(pkg/'include/deep_ep/impls/ep/ubx_dispatch.hpp').write_text(FUSION_HEADERS['ubx_dispatch.hpp'])\n(pkg/'include/deep_ep/comm/rdma_batch_encode.hpp').write_text(FUSION_HEADERS['rdma_batch_encode.hpp'])\nchanges.append('O1+O3+O4+O5 fusion; 4 WR batch, 2 vector encoder calls, final QP-list CQE')\n"+patch[end:]
 patch=patch.replace("p=pkg/'include/deep_ep/comm/rdma_wire.hpp';t=p.read_text();","p=pkg/'include/deep_ep/comm/rdma_wire.hpp';p.write_text(FUSION_HEADERS['rdma_wire_tail.hpp']);t=p.read_text();").replace("old='DEEPEP_RDMA_INLINE uint32_t wqe_blocks(uint32_t count)'","old='DEEPEP_RDMA_INLINE constexpr uint32_t wqe_blocks(uint32_t count)'")
 template.PREP+='\nFUSION_HEADERS='+repr(headers)+'\n'+patch
 source=(HERE/'diagnose_dcd_mtu.py').read_text().replace('dcd-mtu-6473-once.json','ubx-fusion-tail-v2-mtu-once.json').replace('dcd-mtu-preparation.json','ubx-fusion-tail-v2-preparation.json').replace('dcd-mtu-restoration.json','ubx-fusion-tail-v2-restoration.json').replace('dcd-mtu-aligned-run','ubx-fusion-tail-v2-run').replace('/dcd-mtu-aligned-','/ubx-fusion-tail-v2-')
 source=source.replace('for label,rev in specs.SPECS[:1]:','for label,rev in specs.SPECS[6:7]:')
 ns={'__name__':'fusion','__file__':str(HERE/'diagnose_dcd_mtu.py')};exec(compile(source,'fusion.py','exec'),ns);ns['main']()

if __name__=='__main__':main()
