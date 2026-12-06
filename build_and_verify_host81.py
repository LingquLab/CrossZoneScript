"""Green launcher: build fresh ea22c8a wheel+venv on .81 and immediately run full NPU verification."""

import io
import json
import sys
import contextlib

import build_combine_host81 as bld
import verify_combine_host81 as ver


def run_capture(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    lines = [l for l in buf.getvalue().splitlines() if l.strip()]
    return json.loads(lines[-1]) if lines else {"status": "EMPTY"}


def main():
    b_res = run_capture(bld.main)
    if b_res.get("status") != "BUILD_AND_CPU_IMPORT_PASS":
        sys.stdout.write(json.dumps({"build": b_res}, ensure_ascii=True, separators=(",", ":")) + "\n")
        return
    v_res = run_capture(ver.main)
    out = {
        "build": {
            "status": b_res["status"],
            "root": b_res["root"],
            "wheel_sha256": b_res["wheel_sha256"],
            "wheel_s": b_res.get("timings", {}).get("wheel_s"),
        },
        "verify": v_res,
    }
    line = json.dumps(out, ensure_ascii=True, separators=(",", ":"))
    if len(line.encode("utf-8")) > 3200:
        # Trim verbose error strings if needed while keeping all structured metrics.
        for k in ("d0_err", "d1_err", "worker_err"):
            if k in out["verify"] and isinstance(out["verify"][k], str):
                out["verify"][k] = out["verify"][k][:280]
        line = json.dumps(out, ensure_ascii=True, separators=(",", ":"))
    sys.stdout.write(line + "\n")


if __name__ == "__main__":
    main()
