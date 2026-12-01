"""Capture bounded queue metadata at the existing CQ error trap."""
import pathlib

HERE=pathlib.Path(__file__).resolve().parent
EXTRA=r'''
            if (AscendC::GetBlockIdx() < 8U) {
                auto* diag_wqe = reinterpret_cast<__gm__ uint32_t*>(sq_context->buf_addr);
                AscendC::printf("DCD_CQ_DIAG queue pe=%u qp=%u qpn=%u depth=%u mtu_shift=%u cos=%u cqe_op=%u wqe=%u\n", pe, qp_idx, uint32_t(sq_context->wqn), uint32_t(sq_context->depth), uint32_t(sq_context->mtu_shift), uint32_t(sq_context->db_cos), uint32_t(cqe->op_sr_wqebb), uint32_t(cqe->wqe_counter));
                AscendC::printf("DCD_CQ_DIAG first_wqe_a pe=%u qp=%u words=%08x,%08x,%08x,%08x,%08x,%08x,%08x,%08x\n", pe, qp_idx, diag_wqe[0], diag_wqe[1], diag_wqe[2], diag_wqe[3], diag_wqe[4], diag_wqe[5], diag_wqe[6], diag_wqe[7]);
                AscendC::printf("DCD_CQ_DIAG first_wqe_b pe=%u qp=%u words=%08x,%08x,%08x,%08x,%08x,%08x,%08x,%08x\n", pe, qp_idx, diag_wqe[8], diag_wqe[9], diag_wqe[10], diag_wqe[11], diag_wqe[12], diag_wqe[13], diag_wqe[14], diag_wqe[15]);
            }
'''

def main():
    source=(HERE/'diagnose_dcd_cq_v2.py').read_text().replace('dcd-cq-diagnostic-v2','dcd-wqe-diagnostic-v3').replace('dcd-cq-diag-v2','dcd-wqe-diag-v3').replace('rows[:8]','rows[:20]').replace('len(rows)>=8','len(rows)>=20')
    ns={'__name__':'wqe_diagnostic','__file__':str(HERE/'diagnose_dcd_cq_v2.py')}
    exec(compile(source,'wqe-diagnostic.py','exec'),ns)
    marker="header.write_text(text)"
    assert ns['PATCH'].count(marker)==1
    insertion="text=text.replace('            status = cqe->syndrome;', '            status = cqe->syndrome;'+"+repr(EXTRA)+",1)\n"
    ns['PATCH']=ns['PATCH'].replace(marker,insertion+marker)
    compile(ns['PATCH'],'wqe-remote-patch','exec')
    ns['main']()

if __name__=='__main__':
    main()
