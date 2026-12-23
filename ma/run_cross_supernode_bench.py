#!/usr/bin/env python3
"""Green-side driver: resolves worker endpoints and runs ma/remote_bench.py on worker-0."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

SELECTED = [
    ("worker-0", 0),
    ("worker-1", 1),
    ("worker-2", 2),
    ("worker-3", 3),
    ("worker-8", 4),
    ("worker-9", 5),
    ("worker-10", 6),
    ("worker-11", 7),
]
SELECTED_NAMES = [w for w, _ in SELECTED]


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    conn = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd="hostname", selected_workers=SELECTED_NAMES, timeout=60,
    )
    if not conn.get("all_ok"):
        raise RuntimeError(f"Worker connect failed: {conn}")
    w_map = {w["name"]: w for w in conn["workers"]}
    workers_payload = []
    for wname, idx in SELECTED:
        w = w_map[wname]
        workers_payload.append({
            "name": wname,
            "node_index": idx,
            "ip": w["ip"],
            "ssh_target": w.get("ssh_target") or w["ip"],
            "ssh_port": w["ssh_port"],
            "host": (w.get("stdout") or "").strip(),
        })

    template = (HERE / "remote_bench.py").read_text(encoding="utf-8")
    b64_workers = base64.b64encode(json.dumps(workers_payload).encode()).decode("ascii")
    script = template.replace(
        'WORKERS = json.loads("__WORKERS_JSON_B64__")',
        f'WORKERS = json.loads(base64.b64decode("{b64_workers}").decode())',
    )
    report = mw.run_entry_python(parsed["entry"], key_file, script, timeout=840, ssh_bin=ssh_bin)
    print(json.dumps(report, ensure_ascii=False))
    if not report.get("ok"):
        diag = {
            "error": report.get("error"),
            "superpod_layer1_unique": report.get("superpod_layer1_unique"),
            "stop_train_ok": (report.get("stop_train") or {}).get("ok"),
            "restore_train_ok": (report.get("restore_train") or {}).get("ok"),
            "smoke_attempts": report.get("smoke_attempts"),
            "full_urma_rcs": report.get("full_urma_rcs"),
            "full_urma_diag": report.get("full_urma_diag"),
            "results_count": len(report.get("results") or []),
        }
        sys.stderr.write(json.dumps(diag, ensure_ascii=False)[:2500] + "\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
