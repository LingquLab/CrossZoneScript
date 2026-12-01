"""Report bounded SST crash signatures and partial artifact coverage."""
from collections import Counter
import re


def inspect_crash(case, kernel):
    record = json.loads((case/'unified-result.json').read_text())
    assert record['kernel_sha256'] == kernel and record['returncode'] == -11
    signatures = {
        'signal': rb'(?i)sigsegv|segmentation fault|signal\s+11',
        'assert': rb'(?i)assert(?:ion)?[^\n]{0,160}(?:fail|error)|check failed',
        'unsupported': rb'(?i)(?:unsupported|unknown|illegal|unimplemented)\s+(?:opcode|instruction|isa)',
        'memory': rb'(?i)address out of range|invalid address|invalid memory|out of bounds|invalid pointer',
        'stack': rb'(?i)stack overflow|stack trace|backtrace',
        'engine': rb'(?i)AICore (?:error|exception)|MTE error|vector exception|ABORT|FATAL',
        'cq': rb'WrCQEResp',
    }
    logs = {}
    for name in ('sim.log', 'native-runner.log', 'check.log', 'runner-exception.log'):
        file = case/name
        if not file.is_file():
            continue
        counts = Counter()
        first, last = {}, {}
        last_cq, last_sim, last_pc = None, None, []
        with file.open('rb') as stream:
            for line_number, line in enumerate(stream, 1):
                stamp = re.search(rb'Sim:\s*(\d+)', line)
                if stamp:
                    last_sim = int(stamp[1])
                for label, pattern in signatures.items():
                    if re.search(pattern, line):
                        counts[label] += 1
                        first.setdefault(label, [line_number, last_sim])
                        last[label] = [line_number, last_sim]
                        if label == 'cq':
                            last_cq = last_sim
                        elif label != 'stack':
                            last_pc.extend(piece.decode('ascii') for piece in re.findall(
                                rb'(?i)\bpc\s*[:=]\s*(0x[0-9a-f]{1,16})', line))
        logs[name] = dict(bytes=file.stat().st_size, signatures=dict(counts),
                          first=first, last=last, last_cq_stamp=last_cq,
                          last_sim_stamp=last_sim, fault_pcs=last_pc[-4:])
    trace = case/'OUTPUT/stat_trace'
    file_counts = {kind: len(list(trace.glob(f'Host*_{kind}_layer_trace.json'))) for kind in ('ba', 'dl')}
    core_candidates = sum(item.is_file() for pattern in ('core', 'core.*', 'vgcore.*') for item in case.glob(pattern))
    return dict(case=case.name, kernel_sha256=kernel, returncode=record['returncode'], logs=logs,
                traces=file_counts, core_files=core_candidates,
                profile_dumps=len(list((case/'bin').glob('*_profile.bin'))))
