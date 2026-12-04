"""按通信域所有权释放AIV UB_MEM，最多等待空闲120秒后验证双卡映射及释放。"""
from pathlib import Path
import ep64_ubmem_contract_inspect as inspector


if __name__ == '__main__':
    scripts = Path(__file__).resolve().parent
    inspector.REMOTE = ('RESUME_COMM_OWNERSHIP=True\nWAIT_BEFORE_PROBE=120\nSTATUS_SOURCE=' + repr(
        (scripts / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8'))
        + '\nPROBE_SOURCE=' + repr((scripts / 'vendor/ep64-build/hccl_ubmem_probe.cpp').read_text(encoding='utf-8'))
        + '\n' + (scripts / 'ep64_hccl_ubmem_probe_remote.py').read_text(encoding='utf-8'))
    inspector.main(prefix='ep64-hccl-ubmem-ownership-probe', remote_timeout=680)
