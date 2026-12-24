#!/usr/bin/env python3
"""Read-only check of 08e534e0 worker-0 build logs and CANN/SFS paths."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    cmd = (
        'ls -la /usr/local/Ascend/ 2>&1; '
        'echo "=== SDK ==="; tail -n 25 /tmp/tilexr/d00943142/ma-job-08e534e0-0b5b-4112-a70a-ceed43014e2c/build-e3629554/cmake_sdk.log 2>&1 || true; '
        'echo "=== BENCH ==="; tail -n 25 /tmp/tilexr/d00943142/ma-job-08e534e0-0b5b-4112-a70a-ceed43014e2c/build-e3629554/cmake_bench.log 2>&1 || true; '
        'echo "=== REPO ==="; ls -la /mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-e3629554/ 2>&1 || true'
    )
    res = mw.run_remote(parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000, exec_cmd=cmd, selected_workers=["worker-0"], timeout=45)
    print((res.get("workers") or [{}])[0].get("stdout") or "")


if __name__ == "__main__":
    main()
