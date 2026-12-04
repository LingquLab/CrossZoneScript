"""补齐真实拓扑端点，最多等待120秒后执行双卡UB_MEM建连验证。"""
from pathlib import Path
import ep64_ubmem_contract_inspect as inspector


if __name__ == '__main__':
    scripts = Path(__file__).resolve().parent
    inspector.REMOTE = ('RESUME_ENDPOINT_DESCRIPTORS=True\nWAIT_BEFORE_PROBE=120\nSTATUS_SOURCE=' + repr(
        (scripts / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8'))
        + '\nPROBE_SOURCE=' + repr((scripts / 'vendor/ep64-build/hccl_ubmem_probe.cpp').read_text(encoding='utf-8'))
        + '\n' + (scripts / 'ep64_hccl_ubmem_probe_remote.py').read_text(encoding='utf-8'))
    inspector.main(prefix='ep64-hccl-ubmem-endpoint-probe', remote_timeout=650)
