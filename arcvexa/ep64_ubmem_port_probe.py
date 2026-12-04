"""单卡最小复现UB_MEM端口查询，不改上游代码或系统环境。"""
from pathlib import Path
import ep64_ubmem_contract_inspect as inspector


if __name__ == '__main__':
    scripts = Path(__file__).resolve().parent
    inspector.REMOTE = ('RESUME_COMPILE_INSPECTED=False\nSTATUS_SOURCE=' + repr((scripts / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8'))
        + '\nPROBE_SOURCE=' + repr((scripts / 'vendor/ep64-build/ubmem_port_probe.cpp').read_text(encoding='utf-8'))
        + '\n' + (scripts / 'ep64_ubmem_port_probe_remote.py').read_text(encoding='utf-8'))
    inspector.main(prefix='ep64-ubmem-port-probe', remote_timeout=400)
