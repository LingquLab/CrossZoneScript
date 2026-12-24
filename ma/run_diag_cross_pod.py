#!/usr/bin/env python3
"""Zero-upload green driver: capture exact 8-port hccn_tool hardware deltas for cross-pod vs same-pod P2P."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

TOUCH_3 = ["worker-0", "worker-1", "worker-8"]


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    conn = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd="hostname", selected_workers=TOUCH_3, timeout=60,
    )
    if not conn.get("all_ok"):
        raise RuntimeError(f"connect failed: {conn}")
    workers_payload = [
        {"name": w["name"], "ip": w["ip"],
         "ssh_target": w.get("ssh_target") or w["ip"],
         "ssh_port": w["ssh_port"], "host": (w.get("stdout") or "").strip()}
        for w in conn["workers"]
    ]
    template = (HERE / "diag_cross_pod_ports.py").read_text(encoding="utf-8")
    b64_workers = base64.b64encode(json.dumps(workers_payload).encode()).decode("ascii")
    script = template.replace(
        'ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")',
        f'ALL_WORKERS = json.loads(base64.b64decode("{b64_workers}").decode())',
    )
    rep = mw.run_entry_python(parsed["entry"], key_file, script, timeout=480, ssh_bin=ssh_bin)
    print(f"OK={rep.get('ok')} ELAPSED={rep.get('elapsed_s')} RESTORE={rep.get('restore_ok')} ERR={rep.get('error')}")
    for tag, info in (rep.get("data") or {}).items():
        print(f"=== {tag} ok={info.get('ok')} bw={info.get('bw')} ===")
        for port, d in sorted((info.get("diff") or {}).items()):
            # Print key TX/RX/pause/err fields concisely
            keep = {k: v for k, v in d.items() if any(t in k for t in ("flit", "ctph", "compact", "pfc", "pause", "err", "retry", "ecn", "cnp", "drop", "ntph"))}
            print(f"  {port}: " + json.dumps(keep))
    if not rep.get("ok"):
        sys.stderr.write(f"FAILED: {rep.get('error')}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
