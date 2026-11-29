"""Correlate the failed CANN 9.2.2 LocalReturn launches with exact binary line tables."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import subprocess

os.environ["TILEXR_VALIDATION_RUN_LABEL"] = "ht-intra-decode"
import remote
from matrix import SHELL, run_group

ROOT = remote.root
BASE = ROOT.parent / "ht-intra-57848da6-1795965403"
CASE = BASE / "build"
EP = CASE / "src/ep/combine_ht"
OBJECT = EP / "tilexr_ep_ht_local_return_kernel.o"
KERNEL = "tilexr_ep_ht_local_return_kernel"
RESULT = {"log_dir": str(ROOT)}


def pc_sites():
    cases = list(BASE.glob("*_bs*/rank-*.log"))
    if not cases:
        return []
    starts = [path.stat().st_mtime for path in cases]
    fields = Counter()
    reason = Counter()
    matched_logs = set()
    for group in ("debug/plog", "run/plog", "plog"):
        for path in (Path.home() / "ascend/log" / group).glob("plog-*.log"):
            if not min(starts) - 60 <= path.stat().st_mtime <= max(starts) + 180:
                continue
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - 1024 * 1024))
                lines = stream.read().decode(errors="replace").splitlines()
            if not any(KERNEL in line for line in lines):
                continue
            matched_logs.add(path)
            for line in lines:
                start = re.search(r"pc start:\s*(0x[0-9a-f]+)", line, re.I)
                current = re.search(r"current:\s*(0x[0-9a-f]+)", line, re.I)
                if start and current:
                    a, b = int(start[1], 16), int(current[1], 16)
                    delta = (b - a + 2**19) % 2**20 - 2**19
                    error_matches = re.findall(r"\berr(?:or)?[_ ]?(?:code|type)\s*[=:]\s*(?:\(?0x)?([0-9a-fx, ]{1,58})", line, re.I)
                    fields[(delta, tuple(e.strip() for e in error_matches))] += 1
                for pattern in (r"ub address\W{0,3}(?:\w+\W+){0,6}(?:out of range|overflow|not aligned|invalid)",
                                r"mte\d?\W{0,3}(?:instruction|read|write)\W{0,3}(?:\w+\W+){0,5}(?:out of range|overflow|not aligned|invalid)",
                                r"\b(?:mte_ub_rd_ovflw|mte_ub_wr_ovflw|vec_data_excp_mte|mte_err_instr_illegal_cfg|mte_err_addr_misalign)\b"):
                    for value in re.findall(pattern, line, re.I):
                        safe = " ".join(w.lower() for w in re.findall(r"[a-z_]+", value, re.I)
                                       if w.lower() in {"ub", "address", "mte", "mte2", "mte3", "instruction",
                                                        "read", "write", "out", "of", "range", "overflow", "not",
                                                        "aligned", "invalid", "is", "configured", "value"}
                                       or w.lower().startswith(("mte_", "vec_")))
                        reason[safe] += 1
    RESULT["device"] = {"proc_logs": len(matched_logs), "fault_offsets": fields.most_common(14),
                        "decoded_text": reason.most_common(10)}
    return sorted({row[0] for row in fields})


def text_bytes(path):
    info = subprocess.check_output(["readelf", "-SW", str(path)], text=True)
    match = re.search(r"\]\s*\.text\s+PROGBITS\s+[0-9a-f]+\s+([0-9a-f]+)\s+([0-9a-f]+)", info, re.I)
    start, size = (int(value, 16) for value in match.groups())
    return path.read_bytes()[start:start + size]


def line_mapping(offsets):
    makefile = EP / "CMakeFiles" / (KERNEL + ".dir") / "build.make"
    recipes = [line.split(" && ", 1)[1] for line in makefile.read_text().splitlines()
               if " && " in line and ("/bisheng " in line or "/ld.lld " in line)]
    cc, link = [shlex.split(line) for line in recipes]
    obj, elf = (ROOT / "local_return_debug.rel.o"), (ROOT / "local_return_debug.o")
    cc[-1] = str(obj)
    cc[1:1] = ["-gline-tables-only"]
    link[link.index("-Ttext=0") + 1] = str(obj)
    link[-1] = str(elf)
    for name, cmd in (("compile_debug", cc), ("link_debug", link)):
        if not remote.command(name, SHELL + cmd, 80):
            RESULT["symbols"] = {"stage": name, "errors": remote.result.get("first_errors", [])}
            return
    equal = text_bytes(OBJECT) == text_bytes(elf)
    symbols = subprocess.check_output(["readelf", "-sW", str(elf)], text=True)
    symbol = next(line for line in symbols.splitlines() if line.endswith(" " + KERNEL))
    entry = int(symbol.split()[1], 16)
    output = []
    for offset in offsets:
        if entry + offset < 0 or entry + offset >= len(text_bytes(elf)):
            continue
        decoded = subprocess.check_output(["addr2line", "-i", "-e", str(elf), hex(entry + offset)], text=True)
        framed = [Path(frame.strip()).name for frame in decoded.splitlines() if not frame.startswith("??")]
        output.append([offset, framed[:6]])
    RESULT["symbols"] = {"sha256": sha256(OBJECT.read_bytes()).hexdigest(), "identical_text": equal,
                         "entry": hex(entry), "source_lines": output}


def gather_rounds():
    result = json.loads((BASE / "result.json").read_text())
    if result.get("revision") != "1a619bd8c4e7df7d267b555a06de77b6304bf005":
        raise ValueError("unexpected build provenance")
    rootinfo = remote.write_eid_rootinfo()
    env = dict(os.environ, TILEXR_UDMA_ROOTINFO_PATH=str(rootinfo),
               TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT="16")
    executable = str(CASE / "src/moonep/combine_ht/tilexr_combine_ht_test")
    rows = RESULT["gather"] = {}
    for tokens, cores, total in [(256, 4, 48), (32, 8, 39)]:
        name = f"gather-w64-t{tokens}-a{cores}-q{total}"
        def args(rank):
            return [executable, "--mode", "fused", "--world", "64", "--rank", str(rank), "--device", str(rank),
                    "--local-comm", "1", "--tokens", str(tokens), "--hidden", "128", "--topk", "4",
                    "--chunk", "32", "--splits", "4", "--reduce-begin", "8", "--intra-cores", str(cores),
                    "--reducers", "16", "--iterations", "4", "--domain", "0"]
        logs, row = run_group(name, args, range(8), dict(env, TILEXR_UDMA_SHARED_QP_COUNT=str(total)), 90)
        rows[name] = row
        if logs:
            row["checked_rounds"] = sum(log.count("correctness=pass") for log in logs)
            row["last_stages"] = dict(Counter((re.findall(r"^HT_STAGE (\w+)", log, re.M) or ["none"])[-1]
                                             for log in logs))


try:
    line_mapping(pc_sites())
    gather_rounds()
except (OSError, ValueError, StopIteration, subprocess.SubprocessError) as error:
    RESULT["error_type"] = type(error).__name__
(ROOT / "result.json").write_text(json.dumps(RESULT, indent=2) + "\n")
print("TILEXR_RESULT " + json.dumps(RESULT, ensure_ascii=True, separators=(",", ":")))
