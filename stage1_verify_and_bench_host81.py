"""Green launcher: run full functional verify + official clock-align D0 vs D1 on already-built 487bff9 root."""

import contextlib
import io
import json
import subprocess
import sys

import verify_combine_host81 as ver
import stage1_build_verify_bench_host81 as s1

HOST = "90.90.93.81"
REMOTE_ROOT = "/root/deepep-build-validation/ubx-ep16-combine-487bff9-host81-v1"


def run_capture(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    lines = [l for l in buf.getvalue().splitlines() if l.strip()]
    return json.loads(lines[-1]) if lines else {"status": "EMPTY"}


def main():
    v_res = run_capture(ver.main)
    if v_res.get("status") != "PASS":
        # Preserve pre_detail / errors compactly.
        compact = {k: v for k, v in v_res.items() if k in ("status", "pre", "pre_detail", "d0_st", "d1_st", "worker", "d0_err", "d1_err", "worker_err", "post")}
        for k in ("d0_err", "d1_err", "worker_err"):
            if k in compact and isinstance(compact[k], str):
                compact[k] = compact[k][:300]
        sys.stdout.write(json.dumps({"verify": compact}, ensure_ascii=True, separators=(",", ":")) + "\n")
        return

    v_compact = {
        "status": v_res.get("status"),
        "d0_st": v_res.get("d0_st", {}).get("pass"),
        "d1_st": v_res.get("d1_st", {}).get("pass"),
        "worker": v_res.get("worker", {}).get("pass"),
        "m1_ok": v_res.get("summary", {}).get("m1_ok"),
        "m23_ok": all(x.get("ok") for x in v_res.get("summary", {}).get("m23", {}).values()),
        "edges_ok": all(v_res.get("summary", {}).get("edges", {}).values()),
    }
    pref = ver.find_ssh(HOST)
    cp = subprocess.run([*pref, f"python3 - {REMOTE_ROOT}"], input=s1.REMOTE_CLOCK, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=1200)
    clock = json.loads(cp.stdout.strip().splitlines()[-1]) if cp.returncode == 0 and cp.stdout.strip() else {"rc": cp.returncode, "err": cp.stderr[-400:]}
    out = {"root": REMOTE_ROOT, "verify": v_compact, "clock_disp": clock}
    line = json.dumps(out, ensure_ascii=True, separators=(",", ":"))
    assert len(line.encode("utf-8")) < 3200
    sys.stdout.write(line + "\n")


if __name__ == "__main__":
    main()
