"""Export bounded diagnostic signatures from the saved EP8 run."""
from collections import Counter
import json
from pathlib import Path
import re

home = Path.home()
jobs = home / "tilexr-validation"
baseline = jobs / "ht-4d37ae67-ep8-hccl-1795860540/hccl-aiv-only/launch.log"
cases = jobs / "ht-4d37ae67-multi-jetty-ep8-1795859849"
paths = sorted(cases.glob("return-*/rank-*.log"))
result = {"local_return_logs": len(paths), "hccl_log_present": baseline.is_file()}
if baseline.is_file():
    lines = baseline.read_text(errors="replace").splitlines()
    signatures = Counter()
    for i, line in enumerate(lines):
        if re.search(r"exec.*failed", line, re.I):
            # Typical MPI headers are public formatting metadata. Keep only
            # safe vendor message words and a few numeric error fields.
            context = " ".join(lines[max(0, i - 1):i + 2])
            context = re.sub(r"\[\d+,\d+\]<\w+>:", "", context)
            context = re.sub(r"(?:[A-Za-z]:\\|/)[^ ,;)]+|\b(?:\d{1,3}\.){3}\d{1,3}\b", "[redacted]", context)
            terms = {"exec", "failed", "errno", "ret", "result", "return", "success", "system",
                     "call", "command", "dir", "directory", "file", "log", "rank", "device",
                     "kernel", "read", "write", "create", "thread", "socket", "xpu", "msprof",
                     "warning", "timeout", "error", "hccl", "acl", "model", "version", "profiler",
                     "process", "set", "get", "init", "cfg", "name", "open", "print", "redacted",
                     "unknown", "execvp", "popen", "fork", "send", "receive", "build", "node",
                     "whitelist", "ended", "each", "try", "nonzero", "status", "syscall", "check"}
            for part in re.findall(r"[A-Za-z_][A-Za-z_0-9]*|(?<!\w)-?\d+(?!\w)", context.lower()):
                if part in terms:
                    continue
                if not re.fullmatch(r"-?\d{1,6}", part):
                    context = re.sub(r"\b" + re.escape(part) + r"\b", "_", context, flags=re.I)
            signatures[re.sub(r"\s+", " ", context).strip()[:200]] += 1
    result["hccl_exec_signature"] = signatures.most_common(5)

if paths:
    stamps = [p.stat().st_mtime for p in paths]
    first, last = min(stamps), max(stamps)
    pcs, diagnoses, registers, layouts = Counter(), Counter(), Counter(), Counter()
    extended, member_pcs = Counter(), Counter()
    groups = ("debug/plog", "run/plog", "plog")
    needles = [
        r"MTE[123]?\s*(?:read|write|load|store)?[ _-]*(?:instruction|address|addr|engine|error|exception)",
        r"UB[ _-]*(?:address|addr)(?:[ _:-]*(?:is|out|of|range|bound|overflow|unaligned|invalid|error|beyond|configured|limit|exceed|not|aligned))+",
        r"(?:IFU|CCU|BIU|VEC|MTE|AIC|AI CORE)\s*(?:error|exception)(?:\s+(?:code|type))?",
    ]
    for group in groups:
        logs = sorted((home / "ascend/log" / group).glob("plog-*.log"),
                      key=lambda p: p.stat().st_mtime, reverse=True)[:160]
        for path in logs:
            if not first - 45 <= path.stat().st_mtime <= last + 220:
                continue
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - 1024 * 1024))
                lines = stream.read().decode(errors="replace").splitlines()
            for line in lines:
                err = re.search(r"The extend info:\s*errcode:\s*\((0x[0-9a-f]+),\s*(0x[0-9a-f]+),\s*(0x[0-9a-f]+)\)", line, re.I)
                if err:
                    extended[err.groups()] += 1
                if not re.search(r"\b(?:AIC|AIV|MTE[123]?|UB|PC|vector\s+core)\b", line, re.I):
                    continue
                for needle in needles:
                    for match in re.findall(needle, line, re.I):
                        diagnoses[match.lower()] += 1
                fields = ("start pc", "pc start", "current pc", "pc current", "current", "pc err", "error pc",
                          "err pc", "MTE error info", "vec error info", "error code", "MTE error", "UB addr")
                values = {}
                for field in fields:
                    match = re.search(r"(?<!\w)" + re.escape(field) + r"\s*[:=]\s*(0x[0-9a-f]+)", line, re.I)
                    if match:
                        values[field] = match[1]
                if values:
                    layouts[tuple(values)] += 1
                for field in ("MTE error info", "vec error info", "error code", "MTE error", "UB addr"):
                    if field in values:
                        registers[(field, values[field])] += 1
                base = next((values[tag] for tag in ("start pc", "pc start") if tag in values), None)
                current = next((values[tag] for tag in
                                ("current pc", "pc current", "current", "pc err", "error pc", "err pc")
                                if tag in values), None)
                if base and current:
                    pc_mask = (1 << 20) - 1
                    delta = (int(current, 16) - int(base, 16)) & pc_mask
                    pcs[hex(delta)] += 1
                    signature = re.search(r"error code\s*=\s*(0x[0-9a-f]+|0)\b", line, re.I)
                    bits = signature[1].lower() if signature else None
                    member_pcs[(hex(delta), bits)] += 1
    result["pc_offsets"] = pcs.most_common(12)
    result["device_signatures"] = diagnoses.most_common(18)
    result["error_registers"] = registers.most_common(18)
    result["register_log_fields"] = layouts.most_common(8)
    result["extended_errors"] = extended.most_common(8)
    result["aiv_fault_pcs"] = member_pcs.most_common(12)
print("TILEXR_RESULT " + json.dumps(result, ensure_ascii=True, separators=(",", ":")))
