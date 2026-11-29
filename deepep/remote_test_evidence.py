"""Read task test receipts, terminal diagnostics and last per-rank progress."""
import json
import os
import re
import subprocess

from remote_prepare import BASE


prefix = os.environ.get("DEEPEP_TEST_LOG_PREFIX", "dispatch-test")
attempt = os.environ.get("DEEPEP_TEST_ATTEMPT", "001")
for name in (prefix + "-receipt.json", prefix + "-result.json"):
    path = BASE / name
    if path.exists():
        value = json.loads(path.read_text())
        value.pop("command", None)
        print(json.dumps({"evidence": name, **value}), flush=True)
for suffix in ("stdout", "stderr"):
    path = BASE / (prefix + "." + suffix)
    if path.exists():
        with path.open(errors="replace") as stream:
            text = stream.read()
        selected = []
        frames = []
        for line in text.splitlines():
            frame = re.search(r'File "[^"]+", line \d+.*', line)
            if frame and frame.group() not in frames:
                frames.append(frame.group()[:350])
            if re.search(r"\b\w*(?:Error|Exception)\b|\bSIG[A-Z]+\b|[Hh][Cc][Cc][Ll]|\bE[0-9]{5}\b|exitcode|[Tt]imed?\s*out", line):
                value = line.strip()[:900]
                if value not in selected:
                    selected.append(value)
        diagnostics = selected if len(selected) <= 20 else selected[:12] + selected[-8:]
        print(json.dumps({"log": path.name, "bytes": path.stat().st_size, "diagnostic_lines": diagnostics, "stack_frames": frames[:18]}), flush=True)
root = BASE / ("results/ep32-dispatch-" + attempt + "/bf16-b16")
phases = {}
for path in sorted(root.glob("case_*/normal/progress_rank_*.jsonl")):
    lines = path.read_text().splitlines()
    if lines:
        value = json.loads(lines[-1])
        phase = value["phase"]
        phases[phase] = phases.get(phase, 0) + 1
        if "error" in value:
            print(json.dumps({"rank": value["rank"], "phase": phase, "failed_phase": value.get("failed_phase"), "error": str(value["error"])[:900]}), flush=True)
print(json.dumps({"last_progress_phase_counts": phases}), flush=True)
status = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=30)
idle = sorted({int(value) for value in re.findall(r"No running processes found in NPU\s+(\d+)", status.stdout)})
print(json.dumps({"npu_status_exit": status.returncode, "idle_npu_ids": idle}), flush=True)
