"""复用已编译且未执行的9.2探针；对缺失枚举声明的旧SDK仅核实符号。"""
from pathlib import Path
import ep64_ubmem_contract_inspect as inspector


if __name__ == '__main__':
    scripts = Path(__file__).resolve().parent
    inspector.REMOTE = ('RESUME_COMPILE_INSPECTED=True\nSTATUS_SOURCE=' + repr(
        (scripts / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8'))
        + '\nPROBE_SOURCE=' + repr((scripts / 'vendor/ep64-build/ubmem_port_probe.cpp').read_text(encoding='utf-8'))
        + '\n' + (scripts / 'ep64_ubmem_port_probe_remote.py').read_text(encoding='utf-8'))
    inspector.main(prefix='ep64-ubmem-port-probe-resume', remote_timeout=300)
