"""在已取证的仅链接失败后补齐securec依赖，重新构建并首次执行双卡探针。"""
from pathlib import Path
import ep64_ubmem_contract_inspect as inspector


if __name__ == '__main__':
    scripts = Path(__file__).resolve().parent
    inspector.REMOTE = ('RESUME_SECUREC_LINK=True\nSTATUS_SOURCE=' + repr(
        (scripts / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8'))
        + '\nPROBE_SOURCE=' + repr((scripts / 'vendor/ep64-build/hccl_ubmem_probe.cpp').read_text(encoding='utf-8'))
        + '\n' + (scripts / 'ep64_hccl_ubmem_probe_remote.py').read_text(encoding='utf-8'))
    inspector.main(prefix='ep64-hccl-ubmem-probe-resume', remote_timeout=480)
