"""Collect receipts and bounded exceptions for the baseline attempt only."""
import json
import re
import subprocess

from remote_prepare import BASE


for name in ("baseline-nosync-test-receipt.json", "baseline-nosync-test-result.json"):
    path = BASE / name
    if path.exists():
        report = json.loads(path.read_text())
        report.pop("command", None)
        print(json.dumps({"evidence": name, **report}), flush=True)
for name in ("baseline-nosync-test.stdout", "baseline-nosync-test.stderr"):
    path = BASE / name
    if not path.is_file():
        continue
    diagnostics, frames = [], []
    with path.open(errors="replace") as stream:
        for line in stream:
            frame = re.search(r'File "[^"]+", line \d+.*', line)
            if frame and frame.group() not in frames:
                frames.append(frame.group()[:400])
            if re.search(r"\b\w*(?:Error|Exception)\b|\bSIG[A-Z]+\b|Watchdog|error:|exitcode|timed out", line):
                value = line.strip()[:1000]
                if value not in diagnostics:
                    diagnostics.append(value)
    print(json.dumps({"log": name, "bytes": path.stat().st_size, "diagnostic_lines": diagnostics[:8] + diagnostics[-6:] if len(diagnostics) > 14 else diagnostics, "stack_frames": frames[:25]}), flush=True)
root = BASE / "results/ubx_bs32_ep32_baseline_nosync_02"
counts = {}
for path in sorted(root.glob("case_*/normal/progress_rank_*.jsonl")):
    lines = path.read_text().splitlines()
    if lines:
        value = json.loads(lines[-1])
        counts[value["phase"]] = counts.get(value["phase"], 0) + 1
        if value.get("error") and len(counts) < 5:
            print(json.dumps({"rank": value["rank"], "failed_phase": value.get("failed_phase"), "error": value["error"][:600]}), flush=True)
print(json.dumps({"last_progress_phase_counts": counts}), flush=True)
r = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=30)
idle = sorted({int(value) for value in re.findall(r"No running processes found in NPU\s+(\d+)", r.stdout)})
print(json.dumps({"npu_status_exit": r.returncode, "idle_npu_ids": idle}), flush=True)
